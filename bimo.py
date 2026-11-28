import datetime
import os
import queue
import random
import re
import subprocess
import threading
import time
import tkinter as tk
import webbrowser
from tkinter import scrolledtext

NAME = "BIMO"
HOME = os.path.expanduser("~")
NOTES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "notes.txt")

WAKE = "hey bimo"
CONFIDENCE = 0.6      # raise if BIMO wakes by itself, lower if it ignores you
AWAKE_SECONDS = 10    # how long BIMO waits for a command after "Hey BIMO"

NO_WINDOW = subprocess.CREATE_NO_WINDOW

APPS = {
    "notepad": "notepad",
    "calculator": "calc",
    "paint": "mspaint",
    "chrome": "chrome",
    "vscode": "code",
    "explorer": "explorer",
}

FOLDERS = {
    "downloads": os.path.join(HOME, "Downloads"),
    "documents": os.path.join(HOME, "Documents"),
    "pictures": os.path.join(HOME, "Pictures"),
    "desktop": os.path.join(HOME, "Desktop"),
}

JOKES = [
    "Why do programmers prefer dark mode? Because light attracts bugs.",
    "Why did the developer go broke? He used up all his cache.",
    "There are 10 kinds of people: those who understand binary and those who don't.",
    "A SQL query walks into a bar and asks two tables: can I join you?",
]

NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "fifteen": 15,
    "twenty": 20, "thirty": 30,
}

COMMANDS = [
    "what time is it", "what is the date", "hello", "what can you do",
    "open youtube", "search", "make a note", "read my notes",
    "volume up", "volume down", "mute", "take a screenshot",
    "battery status", "memory status", "tell me a joke",
    "set timer one minute", "set timer five minutes", "set timer ten minutes",
    "exit", "goodbye",
] + [f"open {name}" for name in list(APPS) + list(FOLDERS)]


# ---------- Shared state ----------
log_queue = queue.Queue()        # messages for the window
voice_events = queue.Queue()     # phrases heard by the wake-word listener
speech_lock = threading.Lock()
rec_lock = threading.Lock()
busy = threading.Event()         # set while BIMO is talking or working
recognizer = None
wake_on = False
awake_until = 0


def post(who, text=""):
    log_queue.put((who, text))


def drain_voice():
    while True:
        try:
            voice_events.get_nowait()
        except queue.Empty:
            break


class Busy:
    """Ignore the microphone while BIMO talks, so it doesn't hear itself."""

    def __enter__(self):
        busy.set()

    def __exit__(self, *args):
        if wake_on:
            time.sleep(0.6)
            drain_voice()
        busy.clear()


# ---------- Voice out ----------
def ps(script):
    result = subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        capture_output=True, text=True,
        stdin=subprocess.DEVNULL, creationflags=NO_WINDOW,
    )
    return result.stdout.strip()


def speak(text):
    safe = text.replace("'", "''")
    with speech_lock:
        ps(
            "Add-Type -AssemblyName System.Speech; "
            f"(New-Object System.Speech.Synthesis.SpeechSynthesizer).Speak('{safe}')"
        )


def say(text):
    post("BIMO", text)
    speak(text)


# ---------- One-shot listening (Mic button, searches, notes) ----------
def listen(phrases=None):
    if phrases:
        items = ",".join("'" + p + "'" for p in phrases)
        grammar = (
            "$c = New-Object System.Speech.Recognition.Choices; "
            f"foreach ($p in @({items})) {{ $c.Add($p) }}; "
            "$gb = New-Object System.Speech.Recognition.GrammarBuilder; "
            "$gb.Append($c); "
            "$e.LoadGrammar((New-Object System.Speech.Recognition.Grammar($gb))); "
        )
    else:
        grammar = (
            "$e.LoadGrammar("
            "(New-Object System.Speech.Recognition.DictationGrammar)); "
        )

    script = (
        "Add-Type -AssemblyName System.Speech; "
        "$e = New-Object System.Speech.Recognition.SpeechRecognitionEngine("
        "[System.Globalization.CultureInfo]'en-US'); "
        + grammar
        + "$e.SetInputToDefaultAudioDevice(); "
        "[Console]::Out.WriteLine('READY'); [Console]::Out.Flush(); "
        "$r = $e.Recognize([TimeSpan]::FromSeconds(7)); "
        "if ($r -and $r.Confidence -gt 0.4) { Write-Output $r.Text }"
    )
    proc = subprocess.Popen(
        ["powershell", "-NoProfile", "-Command", script],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True, creationflags=NO_WINDOW,
    )
    proc.stdout.readline()
    post("sys", "Listening... speak now.")
    out, err = proc.communicate()
    if err.strip():
        post("sys", "Mic error: " + err.strip()[:200])
    return out.strip()


# ---------- Always-on listening (Hey BIMO) ----------
def read_recognizer(proc):
    for line in proc.stdout:
        line = line.strip()
        if "|" not in line:
            continue
        conf, text = line.split("|", 1)
        try:
            conf = float(conf.replace(",", "."))
        except ValueError:
            continue
        if conf >= CONFIDENCE and not busy.is_set():
            voice_events.put(text.strip().lower())


def start_recognizer():
    global recognizer
    with rec_lock:
        if recognizer is not None:
            return True
        items = ",".join("'" + p + "'" for p in COMMANDS)
        script = (
            "Add-Type -AssemblyName System.Speech; "
            "$e = New-Object System.Speech.Recognition.SpeechRecognitionEngine("
            "[System.Globalization.CultureInfo]'en-US'); "
            "$c = New-Object System.Speech.Recognition.Choices; "
            f"foreach ($p in @({items})) {{ $c.Add($p) }}; "
            "$g1 = New-Object System.Speech.Recognition.GrammarBuilder; "
            f"$g1.Append('{WAKE}'); "
            "$e.LoadGrammar((New-Object System.Speech.Recognition.Grammar($g1))); "
            "$g2 = New-Object System.Speech.Recognition.GrammarBuilder; "
            "$g2.Append($c); "
            "$e.LoadGrammar((New-Object System.Speech.Recognition.Grammar($g2))); "
            "$g3 = New-Object System.Speech.Recognition.GrammarBuilder; "
            f"$g3.Append('{WAKE}'); $g3.Append($c); "
            "$e.LoadGrammar((New-Object System.Speech.Recognition.Grammar($g3))); "
            "$e.SetInputToDefaultAudioDevice(); "
            "[Console]::Out.WriteLine('READY'); [Console]::Out.Flush(); "
            "while ($true) { "
            "$r = $e.Recognize([TimeSpan]::FromSeconds(10)); "
            "if ($r) { [Console]::Out.WriteLine(('{0:N2}|{1}' -f $r.Confidence, $r.Text)); "
            "[Console]::Out.Flush() } }"
        )
        proc = subprocess.Popen(
            ["powershell", "-NoProfile", "-Command", script],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, creationflags=NO_WINDOW,
        )
        if not proc.stdout.readline():
            proc.kill()
            return False
        recognizer = proc
        threading.Thread(target=read_recognizer, args=(proc,), daemon=True).start()
        return True


def stop_recognizer():
    global recognizer
    with rec_lock:
        if recognizer is not None:
            recognizer.terminate()
            try:
                recognizer.wait(timeout=3)
            except subprocess.TimeoutExpired:
                recognizer.kill()
            recognizer = None


def ask(prompt):
    """Pause the wake-word listener, ask a question, return the spoken answer."""
    stop_recognizer()
    try:
        say(prompt)
        answer = listen()
    finally:
        if wake_on:
            start_recognizer()
    if answer:
        post("You", answer)
    else:
        say("I didn't catch that.")
    return answer


# ---------- Skills ----------
def volume(action):
    keys = {"up": 175, "down": 174, "mute": 173}
    times = 1 if action == "mute" else 5
    ps(
        "$w = New-Object -ComObject WScript.Shell; "
        f"1..{times} | ForEach-Object {{ $w.SendKeys([char]{keys[action]}) }}"
    )
    say({"up": "Volume up.", "down": "Volume down.", "mute": "Toggling mute."}[action])


def screenshot():
    folder = os.path.join(HOME, "Pictures")
    os.makedirs(folder, exist_ok=True)
    name = datetime.datetime.now().strftime("bimo_%Y%m%d_%H%M%S.png")
    path = os.path.join(folder, name)
    safe = path.replace("'", "''")
    ps(
        "Add-Type -AssemblyName System.Windows.Forms,System.Drawing; "
        "$b = [System.Windows.Forms.SystemInformation]::VirtualScreen; "
        "$bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height; "
        "$g = [System.Drawing.Graphics]::FromImage($bmp); "
        "$g.CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size); "
        f"$bmp.Save('{safe}')"
    )
    say(f"Screenshot saved in your Pictures folder as {name}.")


def battery():
    out = ps(
        "(Get-CimInstance Win32_Battery | Select-Object -First 1)"
        ".EstimatedChargeRemaining"
    )
    say(f"Battery is at {out} percent." if out else "I couldn't find a battery.")


def memory():
    out = ps(
        "$o = Get-CimInstance Win32_OperatingSystem; "
        "[math]::Round(($o.TotalVisibleMemorySize - $o.FreePhysicalMemory)"
        " / $o.TotalVisibleMemorySize * 100)"
    )
    say(f"Memory is {out} percent used." if out else "I couldn't read memory.")


def parse_duration(text):
    for word, number in NUMBER_WORDS.items():
        text = re.sub(rf"\b{word}\b", str(number), text)
    m = re.search(r"(\d+)\s*(second|sec|minute|min|hour|hr)", text)
    if not m:
        return None
    n, unit = int(m.group(1)), m.group(2)
    if unit.startswith("h"):
        return n * 3600
    if unit.startswith("m"):
        return n * 60
    return n


def set_timer(command):
    seconds = parse_duration(command)
    if not seconds:
        say("Say it like: remind me in 10 minutes to pray.")
        return
    message = command.split(" to ", 1)[1].strip() if " to " in command else ""

    def fire():
        say(f"Reminder: {message}" if message else "Your timer is done.")

    timer = threading.Timer(seconds, fire)
    timer.daemon = True
    timer.start()
    say(f"Okay, I'll remind you in {seconds // 60} minutes."
        if seconds >= 60 else f"Okay, I'll remind you in {seconds} seconds.")


def add_note(text):
    with open(NOTES_FILE, "a", encoding="utf-8") as f:
        f.write(text + "\n")
    say("Note saved.")


def read_notes():
    if not os.path.exists(NOTES_FILE):
        say("You have no notes yet.")
        return
    with open(NOTES_FILE, encoding="utf-8") as f:
        notes = [line.strip() for line in f if line.strip()]
    if not notes:
        say("You have no notes yet.")
        return
    listing = "\n".join(f"{i}. {n}" for i, n in enumerate(notes, 1))
    post("sys", "Your notes:\n" + listing)
    say(f"You have {len(notes)} notes. The latest is: {notes[-1]}")


def clear_notes():
    if os.path.exists(NOTES_FILE):
        os.remove(NOTES_FILE)
    say("Notes cleared.")


def open_app(command):
    for name, path in FOLDERS.items():
        if name in command:
            if os.path.exists(path):
                os.startfile(path)
                say(f"Opening {name}.")
            else:
                say("I couldn't find that folder.")
            return
    for name, exe in APPS.items():
        if name in command:
            subprocess.Popen(f"start {exe}", shell=True, stdin=subprocess.DEVNULL,
                             creationflags=NO_WINDOW)
            say(f"Opening {name}.")
            return
    say("I don't know that yet.")


def search_web(command):
    query = command.replace("search", "", 1).replace("for", "", 1).strip()
    if not query:
        say("What should I search for?")
        return
    webbrowser.open(f"https://www.google.com/search?q={query}")
    say(f"Searching for {query}.")


def help_me():
    say("I can tell the time and date, open apps and folders, search the web, "
        "change the volume, take screenshots, check battery and memory, "
        "set timers, keep notes, and tell jokes. Say Hey BIMO to wake me up.")


# ---------- Brain ----------
def handle(command):
    command = command.lower().strip()
    if not command:
        return True

    if command in ("exit", "quit", "bye", "goodbye"):
        say("Goodbye!")
        return False
    elif "timer" in command or command.startswith("remind"):
        set_timer(command)
    elif command.startswith("note "):
        add_note(command[5:].strip())
    elif "clear notes" in command:
        clear_notes()
    elif "notes" in command:
        read_notes()
    elif "time" in command:
        say("It's " + datetime.datetime.now().strftime("%I:%M %p"))
    elif "date" in command or "today" in command:
        say("Today is " + datetime.datetime.now().strftime("%A, %d %B %Y"))
    elif "youtube" in command:
        webbrowser.open("https://www.youtube.com")
        say("Opening YouTube.")
    elif "screenshot" in command:
        screenshot()
    elif "volume up" in command or "louder" in command:
        volume("up")
    elif "volume down" in command or "quieter" in command:
        volume("down")
    elif "mute" in command:
        volume("mute")
    elif "battery" in command:
        battery()
    elif "memory" in command or "ram" in command.split():
        memory()
    elif "joke" in command:
        say(random.choice(JOKES))
    elif "what can you do" in command or command == "help":
        help_me()
    elif command.startswith("open "):
        open_app(command)
    elif command.startswith("search"):
        search_web(command)
    elif "hello" in command or "hi" in command.split():
        say("Hello! How can I help?")
    else:
        say("I don't know that yet.")
    return True


def run_voice_command(command):
    if command == "search":
        query = ask("What should I search for?")
        return handle("search " + query) if query else True
    if command == "make a note":
        text = ask("What should I note?")
        return handle("note " + text) if text else True
    return handle(command)


def process_voice(text):
    """Handle one phrase heard by the wake-word listener."""
    global awake_until
    post("sys", f"(heard: {text})")

    if text == WAKE:
        say("Yes?")
        awake_until = time.time() + AWAKE_SECONDS
        return True
    if text.startswith(WAKE + " "):
        command = text[len(WAKE) + 1:]
    elif time.time() < awake_until:
        command = text
    else:
        return True  # not awake: ignore

    awake_until = 0
    post("You", command)
    return run_voice_command(command)


def voice_worker():
    while True:
        text = voice_events.get()
        if not wake_on:
            continue
        with Busy():
            try:
                if not process_voice(text):
                    post("QUIT")
            except Exception as error:
                post("sys", f"Error: {error}")


# ---------- Window ----------
BG = "#0f172a"
PANEL = "#111827"

root = tk.Tk()
root.title("BIMO")
root.geometry("460x640")
root.configure(bg=BG)

chat = scrolledtext.ScrolledText(
    root, wrap="word", state="disabled", bg=PANEL, fg="#e5e7eb",
    font=("Segoe UI", 11), bd=0, padx=12, pady=12,
)
chat.pack(fill="both", expand=True, padx=10, pady=(10, 6))
chat.tag_config("bimo", foreground="#60a5fa")
chat.tag_config("you", foreground="#86efac")
chat.tag_config("sys", foreground="#9ca3af")

wake_var = tk.BooleanVar(value=False)
wake_check = tk.Checkbutton(
    root, text="Hey BIMO (hands-free listening)", variable=wake_var,
    bg=BG, fg="#e5e7eb", selectcolor=PANEL, activebackground=BG,
    activeforeground="white", font=("Segoe UI", 10),
)
wake_check.pack(anchor="w", padx=12)

bottom = tk.Frame(root, bg=BG)
bottom.pack(fill="x", padx=10, pady=(4, 10))

entry = tk.Entry(
    bottom, font=("Segoe UI", 11), bg="#1f2937", fg="white",
    insertbackground="white", relief="flat",
)
entry.pack(side="left", fill="x", expand=True, ipady=8)

mic_btn = tk.Button(
    bottom, text="Mic", width=10, bg="#2563eb", fg="white",
    relief="flat", font=("Segoe UI", 10, "bold"),
)
mic_btn.pack(side="right", padx=(6, 0), ipady=4)

send_btn = tk.Button(
    bottom, text="Send", width=7, bg="#374151", fg="white",
    relief="flat", font=("Segoe UI", 10, "bold"),
)
send_btn.pack(side="right", padx=(6, 0), ipady=4)


def append(who, text):
    label = {"BIMO": "BIMO: ", "You": "You: "}.get(who, "")
    tag = {"BIMO": "bimo", "You": "you"}.get(who, "sys")
    chat.configure(state="normal")
    chat.insert("end", label + text + "\n\n", tag)
    chat.configure(state="disabled")
    chat.see("end")


def poll():
    global wake_on
    while True:
        try:
            who, text = log_queue.get_nowait()
        except queue.Empty:
            break
        if who == "QUIT":
            on_close()
            return
        elif who == "MIC":
            if text == "off":
                mic_btn.config(state="disabled", text="Listening...")
            else:
                mic_btn.config(state="normal", text="Mic")
        elif who == "WAKE_OFF":
            wake_on = False
            wake_var.set(False)
        else:
            append(who, text)
    root.after(100, poll)


def run_in_thread(fn, *args):
    threading.Thread(target=fn, args=args, daemon=True).start()


def process_typed(text):
    with Busy():
        if not handle(text):
            post("QUIT")


def on_send(event=None):
    text = entry.get().strip()
    if not text:
        return
    entry.delete(0, "end")
    post("You", text)
    run_in_thread(process_typed, text)


def voice_session():
    post("MIC", "off")
    stop_recognizer()
    with Busy():
        try:
            heard = listen(COMMANDS)
            if not heard:
                say("I didn't catch that.")
                return
            post("You", heard)
            if not run_voice_command(heard):
                post("QUIT")
        finally:
            if wake_on:
                start_recognizer()
            post("MIC", "on")


def on_mic():
    run_in_thread(voice_session)


def apply_wake(on):
    if on:
        if start_recognizer():
            post("sys", "Hey BIMO is ON. Say 'Hey BIMO', wait for 'Yes?', "
                        "then give a command. Or say it all at once.")
        else:
            post("sys", "I couldn't start the microphone. "
                        "Check Windows microphone settings.")
            post("WAKE_OFF")
    else:
        stop_recognizer()
        post("sys", "Hey BIMO is OFF.")


def on_wake_toggle():
    global wake_on
    wake_on = bool(wake_var.get())
    run_in_thread(apply_wake, wake_on)


def on_close():
    stop_recognizer()
    root.destroy()


entry.bind("<Return>", on_send)
send_btn.config(command=on_send)
mic_btn.config(command=on_mic)
wake_check.config(command=on_wake_toggle)
root.protocol("WM_DELETE_WINDOW", on_close)

post("sys", "Type a command and press Enter, tap Mic, or tick 'Hey BIMO' "
            "for hands-free.\n"
            "Try: what time is it, open notepad, tell me a joke, what can you do.")
run_in_thread(voice_worker)
run_in_thread(say, "Hello, I'm BIMO.")
entry.focus()
poll()
root.mainloop()
stop_recognizer()