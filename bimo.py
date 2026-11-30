import datetime
import math
import os
import queue
import random
import re
import subprocess
import threading
import time
import tkinter as tk
import urllib.parse
import urllib.request
import webbrowser
from tkinter import scrolledtext

NAME = "BIMO"
SAY_AS = "Beemo"      # how the voice pronounces BIMO (try "Bee mo" or "Bimmo")
HOME = os.path.expanduser("~")
ASSET_DIR = os.path.dirname(os.path.abspath(__file__))
NOTES_FILE = os.path.join(ASSET_DIR, "notes.txt")
CHAR_PNG = os.path.join(ASSET_DIR, "bimo_character.png")
ICON_PNG = os.path.join(ASSET_DIR, "bimo_icon.png")

WAKE = "hey bimo"
CONFIDENCE = 0.6      # raise if BIMO wakes by itself, lower if it ignores you
AWAKE_SECONDS = 10    # how long BIMO waits for a command after "Hey BIMO"
SHOW_CHAT_AT_START = False   # True = open the chat window when BIMO starts
TRANSPARENT = "#010101"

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

PROCS = {
    "notepad": "notepad.exe",
    "calculator": "CalculatorApp.exe",
    "paint": "mspaint.exe",
    "chrome": "chrome.exe",
    "vscode": "Code.exe",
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
    "exit", "goodbye", "lock pc", "shut down", "cancel shutdown",
    "what is the weather", "play a song",
] + [f"open {name}" for name in list(APPS) + list(FOLDERS)] \
  + [f"close {name}" for name in PROCS]


# ---------- Shared state ----------
log_queue = queue.Queue()        # messages for the window and character
voice_events = queue.Queue()     # phrases heard by the wake-word listener
speech_lock = threading.Lock()
rec_lock = threading.Lock()
busy = threading.Event()         # set while BIMO is talking or working
recognizer = None
wake_on = False
awake_until = 0

char_state = {"mode": "idle"}    # idle, speaking or listening
bubble_text = ""
bubble_until = 0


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
    post("STATE", "speaking")
    try:
        spoken = re.sub(r"\bbimo\b", SAY_AS, text, flags=re.IGNORECASE)
        safe = spoken.replace("'", "''")
        with speech_lock:
            ps(
                "Add-Type -AssemblyName System.Speech; "
                "(New-Object System.Speech.Synthesis.SpeechSynthesizer)"
                f".Speak('{safe}')"
            )
    except Exception as error:
        post("sys", f"Voice error: {error}")
    finally:
        post("STATE", "idle")


def say(text):
    post("BIMO", text)
    speak(text)


# ---------- One-shot listening (Mic, searches, notes) ----------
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
    post("STATE", "listening")
    post("BUBBLE", "Listening...")
    post("sys", "Listening... speak now.")
    out, err = proc.communicate()
    post("STATE", "idle")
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


def lock_pc():
    say("Locking your PC.")
    time.sleep(1.5)
    subprocess.run(["rundll32.exe", "user32.dll,LockWorkStation"],
                   creationflags=NO_WINDOW)


def shutdown_pc():
    subprocess.run(["shutdown", "/s", "/t", "30"], creationflags=NO_WINDOW)
    say("Shutting down in 30 seconds. Say cancel shutdown to stop it.")


def cancel_shutdown():
    subprocess.run(["shutdown", "/a"], creationflags=NO_WINDOW)
    say("Shutdown cancelled.")


def close_app(command):
    for name, exe in PROCS.items():
        if name in command:
            result = subprocess.run(["taskkill", "/IM", exe],
                                    capture_output=True, text=True,
                                    creationflags=NO_WINDOW)
            say(f"Closing {name}." if result.returncode == 0
                else f"{name} doesn't seem to be open.")
            return
    say("I don't know that app yet.")


def weather(command):
    place = command.split(" in ", 1)[1].strip() if " in " in command else ""
    try:
        url = "https://wttr.in/" + urllib.parse.quote(place) + "?format=%C,+%t"
        req = urllib.request.Request(url, headers={"User-Agent": "curl/8.0"})
        with urllib.request.urlopen(req, timeout=8) as r:
            text = r.read().decode("utf-8", "ignore").strip()
        text = text.replace("\u00b0C", " degrees").replace("+", "")
        text = text.replace("-", "minus ")
        where = f" in {place}" if place else ""
        say(f"Weather{where}: {text}.")
    except Exception:
        say("I couldn't get the weather. Check your internet.")


def play_song(command):
    query = command.replace("play", "", 1).strip()
    if not query:
        say("What should I play?")
        return
    search = ("https://www.youtube.com/results?search_query="
              + urllib.parse.quote_plus(query))
    url = search
    try:
        req = urllib.request.Request(search, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=8) as r:
            html = r.read().decode("utf-8", "ignore")
        m = re.search(r'"videoId":"([\w-]{11})"', html)
        if m:
            url = "https://www.youtube.com/watch?v=" + m.group(1)
    except Exception:
        pass
    webbrowser.open(url)
    say(f"Playing {query}.")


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
    elif command.startswith("play "):
        play_song(command)
    elif "cancel shutdown" in command:
        cancel_shutdown()
    elif "shut down" in command or "shutdown" in command:
        shutdown_pc()
    elif command.startswith("lock"):
        lock_pc()
    elif command.startswith("close "):
        close_app(command)
    elif "weather" in command:
        weather(command)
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
    if command == "play a song":
        query = ask("What should I play?")
        return handle("play " + query) if query else True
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


# ---------- Character window (the floating BIMO) ----------
BG = "#0f172a"
PANEL = "#111827"

root = tk.Tk()
root.title("BIMO")
root.overrideredirect(True)
root.attributes("-topmost", True)
root.attributes("-transparentcolor", TRANSPARENT)
root.configure(bg=TRANSPARENT)

CW, CH = 300, 380
sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
root.geometry(f"{CW}x{CH}+{sw - CW - 20}+{sh - CH - 60}")

canvas = tk.Canvas(root, width=CW, height=CH, bg=TRANSPARENT,
                   highlightthickness=0, bd=0)
canvas.pack()


def load_image(path):
    try:
        return tk.PhotoImage(file=path)
    except tk.TclError:
        return None


char_img = load_image(CHAR_PNG)
icon_img = load_image(ICON_PNG)
if icon_img:
    try:
        root.iconphoto(True, icon_img)
    except tk.TclError:
        pass


def rounded_rect(x1, y1, x2, y2, r, **kw):
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
           x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
           x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return canvas.create_polygon(pts, smooth=True, **kw)


def draw_character():
    canvas.delete("char")
    t = time.time()
    mode = char_state["mode"]
    bob = math.sin(t * 2) * 3
    cx, cy, r = CW // 2, 275 + bob, 100

    # glowing ring behind the badge: cyan when speaking, green when listening
    if mode in ("speaking", "listening"):
        speed = 10 if mode == "speaking" else 8
        color = "#67e8f9" if mode == "speaking" else "#86efac"
        pr = r + 6 + (math.sin(t * speed) + 1) * 4
        canvas.create_oval(cx - pr, cy - pr, cx + pr, cy + pr,
                           outline=color, width=3, tags="char")

    if char_img:
        canvas.create_image(cx, cy, image=char_img, tags="char")
    else:
        canvas.create_oval(cx - r, cy - r, cx + r, cy + r, fill=BG,
                           outline="#2563eb", width=4, tags="char")
        canvas.create_text(cx, cy, text="BIMO", fill="#67e8f9",
                           font=("Segoe UI", 28, "bold"), tags="char")

    # status dot: green when "Hey BIMO" is on
    dot = "#86efac" if wake_on else "#475569"
    canvas.create_oval(cx + 55, cy + 55, cx + 75, cy + 75, fill=dot,
                       outline=BG, width=3, tags="char")


def draw_bubble():
    canvas.delete("bubble")
    if not bubble_text or time.time() > bubble_until:
        return
    txt = bubble_text if len(bubble_text) <= 150 else bubble_text[:147] + "..."
    item = canvas.create_text(150, 145, text=txt, width=230, anchor="s",
                              justify="center", fill="#0f172a",
                              font=("Segoe UI", 10), tags="bubble")
    x1, y1, x2, y2 = canvas.bbox(item)
    pad = 10
    rounded_rect(x1 - pad, y1 - pad, x2 + pad, y2 + pad, 14, fill="white",
                 outline="#93c5fd", width=2, tags="bubble")
    canvas.create_polygon(142, y2 + pad, 158, y2 + pad, 150, y2 + pad + 10,
                          fill="white", outline="#93c5fd", tags="bubble")
    canvas.tag_raise(item)


def animate():
    draw_character()
    draw_bubble()
    root.after(50, animate)


# ---------- Chat window (opens when you click the character) ----------
chat_win = tk.Toplevel(root)
chat_win.title("BIMO")
chat_win.geometry("460x640")
chat_win.configure(bg=BG)
chat_win.protocol("WM_DELETE_WINDOW", chat_win.withdraw)
chat_win.withdraw()

chat = scrolledtext.ScrolledText(
    chat_win, wrap="word", state="disabled", bg=PANEL, fg="#e5e7eb",
    font=("Segoe UI", 11), bd=0, padx=12, pady=12,
)
chat.pack(fill="both", expand=True, padx=10, pady=(10, 6))
chat.tag_config("bimo", foreground="#60a5fa")
chat.tag_config("you", foreground="#86efac")
chat.tag_config("sys", foreground="#9ca3af")

wake_var = tk.BooleanVar(root, value=False)
wake_check = tk.Checkbutton(
    chat_win, text="Hey BIMO (hands-free listening)", variable=wake_var,
    bg=BG, fg="#e5e7eb", selectcolor=PANEL, activebackground=BG,
    activeforeground="white", font=("Segoe UI", 10),
)
wake_check.pack(anchor="w", padx=12)

bottom = tk.Frame(chat_win, bg=BG)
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
    global wake_on, bubble_text, bubble_until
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
        elif who == "STATE":
            char_state["mode"] = text
            if text == "idle":
                bubble_until = min(bubble_until, time.time() + 3)
        elif who == "BUBBLE":
            bubble_text = text
            bubble_until = time.time() + 8
        else:
            append(who, text)
            if who == "BIMO":
                bubble_text = text
                bubble_until = time.time() + 60
    root.after(100, poll)


def run_in_thread(fn, *args):
    threading.Thread(target=fn, args=args, daemon=True).start()


def process_typed(text):
    with Busy():
        try:
            if not handle(text):
                post("QUIT")
        except Exception as error:
            post("sys", f"Error: {error}")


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
        except Exception as error:
            post("sys", f"Error: {error}")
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
            post("BUBBLE", "Hey BIMO is on. I'm listening.")
        else:
            post("sys", "I couldn't start the microphone. "
                        "Check Windows microphone settings.")
            post("BUBBLE", "I couldn't start the microphone.")
            post("WAKE_OFF")
    else:
        stop_recognizer()
        post("sys", "Hey BIMO is OFF.")
        post("BUBBLE", "Hey BIMO is off.")


def on_wake_toggle():
    global wake_on
    wake_on = bool(wake_var.get())
    run_in_thread(apply_wake, wake_on)


def on_close():
    stop_recognizer()
    root.destroy()


def toggle_chat():
    if chat_win.state() == "withdrawn":
        x = root.winfo_x() - 470
        if x < 0:
            x = root.winfo_x() + CW + 10
        y = max(0, min(root.winfo_y() - 260, sh - 700))
        chat_win.geometry(f"460x640+{x}+{y}")
        chat_win.deiconify()
        chat_win.lift()
        entry.focus_force()
    else:
        chat_win.withdraw()


# ---------- Mouse: drag, click and right-click menu ----------
drag = {"dx": 0, "dy": 0, "sx": 0, "sy": 0, "moved": False}


def on_press(e):
    drag["dx"] = e.x_root - root.winfo_x()
    drag["dy"] = e.y_root - root.winfo_y()
    drag["sx"], drag["sy"] = e.x_root, e.y_root
    drag["moved"] = False


def on_drag(e):
    if abs(e.x_root - drag["sx"]) > 4 or abs(e.y_root - drag["sy"]) > 4:
        drag["moved"] = True
    if drag["moved"]:
        root.geometry(f"+{e.x_root - drag['dx']}+{e.y_root - drag['dy']}")


def on_release(e):
    if not drag["moved"]:
        toggle_chat()


menu = tk.Menu(root, tearoff=0)
menu.add_command(label="Open / hide chat", command=toggle_chat)
menu.add_command(label="Listen now (Mic)", command=on_mic)
menu.add_checkbutton(label="Hey BIMO (hands-free)", variable=wake_var,
                     command=on_wake_toggle)
menu.add_separator()
menu.add_command(label="Quit BIMO", command=on_close)


def show_menu(e):
    try:
        menu.tk_popup(e.x_root, e.y_root)
    finally:
        menu.grab_release()


canvas.bind("<ButtonPress-1>", on_press)
canvas.bind("<B1-Motion>", on_drag)
canvas.bind("<ButtonRelease-1>", on_release)
canvas.bind("<Button-3>", show_menu)

entry.bind("<Return>", on_send)
send_btn.config(command=on_send)
mic_btn.config(command=on_mic)
wake_check.config(command=on_wake_toggle)

post("sys", "Type a command and press Enter, tap Mic, or tick 'Hey BIMO' "
            "for hands-free.\n"
            "Try: what time is it, open notepad, tell me a joke, what can you do.")
if char_img is None:
    post("sys", "I couldn't find bimo_character.png in my folder, so I'm using "
                "a plain badge. Put the image files next to bimo.py.")
run_in_thread(voice_worker)
run_in_thread(say, "Hi, I'm BIMO! Click me to chat, or right-click for options.")
if SHOW_CHAT_AT_START:
    root.after(300, toggle_chat)
poll()
animate()
root.mainloop()
stop_recognizer()