import datetime
import os
import random
import re
import subprocess
import threading
import webbrowser

NAME = "BIMO"
HOME = os.path.expanduser("~")
NOTES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "notes.txt")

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

# NEW: wake word settings
WAKE_PHRASES = ["hey bimo", "hey beemo", "hey bee mo", "hey bemo"]
WAKE_CONFIDENCE = 0.5

COMMANDS = [
    "what time is it", "what is the date", "hello", "what can you do",
    "open youtube", "search", "make a note", "read my notes",
    "volume up", "volume down", "mute", "take a screenshot",
    "battery status", "memory status", "tell me a joke",
    "set timer one minute", "set timer five minutes", "set timer ten minutes",
    "hands free mode", "stop listening",
    "exit", "goodbye",
] + [f"open {name}" for name in list(APPS) + list(FOLDERS)]


# ---------- Voice ----------
def ps(script):
    result = subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        capture_output=True, text=True,
    )
    return result.stdout.strip()


def speak(text):
    safe = text.replace("'", "''")
    ps(
        "Add-Type -AssemblyName System.Speech; "
        f"(New-Object System.Speech.Synthesis.SpeechSynthesizer).Speak('{safe}')"
    )


def say(text):
    print(f"{NAME}: {text}")
    speak(text)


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
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    proc.stdout.readline()
    print("BIMO: Listening... speak now.")
    out, err = proc.communicate()
    if err.strip():
        print("Mic error:", err.strip()[:300])
    return out.strip()


# NEW: waits until it hears "Hey BIMO"
def wait_for_wake():
    items = ",".join("'" + p + "'" for p in WAKE_PHRASES)
    script = (
        "Add-Type -AssemblyName System.Speech; "
        "$e = New-Object System.Speech.Recognition.SpeechRecognitionEngine("
        "[System.Globalization.CultureInfo]'en-US'); "
        "$c = New-Object System.Speech.Recognition.Choices; "
        f"foreach ($p in @({items})) {{ $c.Add($p) }}; "
        "$gb = New-Object System.Speech.Recognition.GrammarBuilder; "
        "$gb.Append($c); "
        "$e.LoadGrammar((New-Object System.Speech.Recognition.Grammar($gb))); "
        "$e.SetInputToDefaultAudioDevice(); "
        "[Console]::Out.WriteLine('READY'); [Console]::Out.Flush(); "
        "while ($true) { "
        "$r = $e.Recognize([TimeSpan]::FromSeconds(30)); "
        "if ($r -and $r.Confidence -gt " + str(WAKE_CONFIDENCE) + ") { "
        "[Console]::Out.WriteLine('WAKE'); [Console]::Out.Flush(); break } }"
    )
    proc = subprocess.Popen(
        ["powershell", "-NoProfile", "-Command", script],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        ready = proc.stdout.readline()
        if not ready.strip():
            print("Mic error:", proc.stderr.read().strip()[:300])
            return False
        print("BIMO: Waiting for 'Hey BIMO'... (Ctrl+C to stop)")
        line = proc.stdout.readline()
        return line.strip() == "WAKE"
    finally:
        proc.kill()
        proc.wait()


# NEW: one spoken command, including follow-up questions
def voice_to_command():
    cmd = listen(COMMANDS)
    if not cmd:
        say("I didn't catch that.")
        return None
    print(f"You said: {cmd}")

    if cmd == "search":
        say("What should I search for?")
        query = listen()
        if not query:
            say("I didn't catch that.")
            return None
        print(f"You said: {query}")
        return "search " + query

    if cmd == "make a note":
        say("What should I note?")
        text = listen()
        if not text:
            say("I didn't catch that.")
            return None
        print(f"You said: {text}")
        return "note " + text

    return cmd


# NEW: hands-free mode
def hands_free():
    say("Hands free mode on. Say Hey BIMO, then your command. "
        "Say stop listening to leave.")
    try:
        while True:
            if not wait_for_wake():
                say("I lost the microphone. Leaving hands free mode.")
                return True
            say("Yes?")
            cmd = voice_to_command()
            if cmd is None:
                continue
            if cmd == "stop listening":
                say("Leaving hands free mode.")
                return True
            if "hands free" in cmd:
                say("I'm already in hands free mode.")
                continue
            if not handle(cmd):
                return False
    except KeyboardInterrupt:
        print()
        say("Leaving hands free mode.")
        return True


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
    print("--- Your notes ---")
    for i, n in enumerate(notes, 1):
        print(f"{i}. {n}")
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
            subprocess.Popen(f"start {exe}", shell=True)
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
        "set timers, keep notes, tell jokes, and listen hands free.")


# ---------- Brain ----------
def handle(command):
    command = command.lower().strip()
    if not command:
        return True

    if command in ("exit", "quit", "bye", "goodbye"):
        say("Goodbye!")
        return False
    elif "hands free" in command or "hands-free" in command:
        return hands_free()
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


# ---------- Main loop ----------
say("Hello, I'm BIMO. Type a command, press Enter to speak, "
    "or type 'hands free'.")
running = True
while running:
    typed = input("You (Enter to speak): ")
    if typed.strip() == "":
        typed = voice_to_command()
        if typed is None:
            continue
    running = handle(typed)