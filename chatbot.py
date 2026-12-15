"""
Elder AI Chatbot - a simple desktop chat window backed by a local Gemma 4 model.

The assistant is called Pip. Its animated face sits at the top of the window,
and the chat sits underneath it.

The model is served locally by Ollama (https://ollama.com). Nothing is sent to
the internet: every message goes to the Ollama server running on this machine.

Pip first asks who is talking, then loads the facts saved for that person (see
memory.py). Saying "remember that ..." saves a new fact, and "update my
information" changes one. Chats are not saved.

Run:
    python chatbot.py
"""

import json
import math
import os
import queue
import random
import re
import sqlite3
import threading
import time
import tkinter as tk
from tkinter import scrolledtext

import requests

from memory import Memory, fact_to_remember, wants_update

# ---------------------------------------------------------------------------
# Configuration (can be overridden with environment variables)
# ---------------------------------------------------------------------------
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")
MODEL_NAME = os.environ.get("ELDER_AI_MODEL", "gemma4:e2b")
DB_PATH = os.environ.get(
    "ELDER_AI_DB",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "pip_memory.db"),
)

SYSTEM_PROMPT = (
    "Your name is Pip. You are a kind, patient and friendly assistant for older adults. "
    "Use simple, clear language and short sentences. Avoid jargon. "
    "Be warm and encouraging. If a question is about health, medicine or "
    "an emergency, give helpful general information and gently remind the "
    "user to contact their doctor, a family member, or emergency services."
)

# Look and feel
BG_COLOR = "#000000"
FG_COLOR = "#FFFFFF"
INPUT_BG = "#1a1a1a"
BUTTON_BG = "#333333"
FONT = ("Helvetica", 14)
FONT_BOLD = ("Helvetica", 14, "bold")
FONT_TITLE = ("Helvetica", 24, "bold")
BUTTON_STYLE = dict(
    bg=BUTTON_BG,
    fg=FG_COLOR,
    activebackground="#555555",
    activeforeground=FG_COLOR,
    font=FONT,
    relief=tk.FLAT,
    padx=12,
)

# Pip's face
FACE_SIZE = 200          # diameter of the face in pixels
FACE_COLOR = "#FFFFFF"
FACE_OUTLINE = "#E8E8E8"
FEATURE_COLOR = "#2B2B2B"  # eyes and mouth
CHEEK_COLOR = "#FFC9D6"
MOUTH_INSIDE = "#5A2A2A"
FRAME_MS = 33            # about 30 frames per second
BLINK_SECONDS = 0.18     # how long one blink takes


def build_system_prompt(name: str, facts: list[str]) -> str:
    """Pip's instructions, plus who Pip is talking to and what it knows about them."""
    prompt = (
        f"{SYSTEM_PROMPT}\n\n"
        f"You are talking with {name}. You can only save something for next time when "
        "they start a message with 'Remember that'. If they want you to remember "
        "something, tell them to say it that way. You cannot change saved facts "
        "yourself. If they want to change one, tell them to say 'Update my information'."
    )
    if facts:
        prompt += (
            f"\n\nThese are facts {name} asked you to remember, in {name}'s own words "
            f"('I' and 'my' mean {name}). Use them when they are helpful:\n"
            + "\n".join(f"- {fact}" for fact in facts)
        )
    else:
        prompt += f"\n\nYou have no saved facts about {name} yet."
    return prompt


class OllamaChat:
    """Keeps the conversation history and talks to the local Ollama server."""

    def __init__(self, model: str, base_url: str, system_prompt: str):
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.messages = [{"role": "system", "content": system_prompt}]

    def stream_reply(self, user_text: str):
        """Send the user's message and yield the reply piece by piece."""
        self.messages.append({"role": "user", "content": user_text})
        payload = {"model": self.model, "messages": self.messages, "stream": True}

        reply_parts = []
        with requests.post(
            f"{self.base_url}/api/chat", json=payload, stream=True, timeout=300
        ) as resp:
            resp.raise_for_status()
            for line in resp.iter_lines():
                if not line:
                    continue
                chunk = json.loads(line)
                if "error" in chunk:
                    raise RuntimeError(chunk["error"])
                piece = chunk.get("message", {}).get("content", "")
                if piece:
                    reply_parts.append(piece)
                    yield piece
                if chunk.get("done"):
                    break

        self.messages.append({"role": "assistant", "content": "".join(reply_parts)})

    def set_system_prompt(self, system_prompt: str):
        self.messages[0] = {"role": "system", "content": system_prompt}

    def reset(self):
        self.messages = self.messages[:1]  # keep only the system prompt


class PipFace:
    """A round, friendly animated face drawn on a Tkinter canvas.

    It gently floats up and down, blinks every few seconds, smiles while
    idle, and moves its mouth while Pip is talking.
    """

    def __init__(self, parent: tk.Widget, size: int = FACE_SIZE):
        self.size = size
        self.canvas = tk.Canvas(
            parent, height=size + 40, bg=BG_COLOR, highlightthickness=0
        )
        self.talking = False
        self.blink_started = None
        self.next_blink = time.monotonic() + random.uniform(1.5, 3.5)
        self.animate()

    def eye_openness(self, now: float) -> float:
        """1.0 = eyes fully open, 0.0 = closed. Handles the blink timing."""
        if self.blink_started is None and now >= self.next_blink:
            self.blink_started = now
        if self.blink_started is None:
            return 1.0
        t = (now - self.blink_started) / BLINK_SECONDS
        if t >= 1.0:
            self.blink_started = None
            # Sometimes do a quick double blink, which looks more natural.
            gap = 0.25 if random.random() < 0.2 else random.uniform(2.5, 5.5)
            self.next_blink = now + gap
            return 1.0
        return abs(1.0 - 2.0 * t)  # close, then open again

    def animate(self):
        self.draw(time.monotonic())
        self.canvas.after(FRAME_MS, self.animate)

    def draw(self, now: float):
        c = self.canvas
        c.delete("all")
        width = c.winfo_width() or 800
        height = int(c["height"])
        r = self.size / 2
        cx = width / 2
        cy = height / 2 + 4 * math.sin(now * 2 * math.pi / 3.0)  # gentle float

        # Head
        c.create_oval(cx - r, cy - r, cx + r, cy + r,
                      fill=FACE_COLOR, outline=FACE_OUTLINE, width=3)

        # Rosy cheeks
        for side in (-1, 1):
            x = cx + side * r * 0.58
            y = cy + r * 0.18
            c.create_oval(x - r * 0.14, y - r * 0.08, x + r * 0.14, y + r * 0.08,
                          fill=CHEEK_COLOR, outline=CHEEK_COLOR)

        # Eyes (with a little sparkle when open)
        openness = self.eye_openness(now)
        ew = r * 0.12
        eh = max(r * 0.19 * openness, 2)
        ey = cy - r * 0.18
        for side in (-1, 1):
            ex = cx + side * r * 0.36
            c.create_oval(ex - ew, ey - eh, ex + ew, ey + eh,
                          fill=FEATURE_COLOR, outline=FEATURE_COLOR)
            if openness > 0.6:
                hx, hy, hr = ex - ew * 0.3, ey - eh * 0.4, ew * 0.35
                c.create_oval(hx - hr, hy - hr, hx + hr, hy + hr,
                              fill=FACE_COLOR, outline=FACE_COLOR)

        # Mouth
        if self.talking:
            # Open and close the mouth like speaking.
            open_amount = (math.sin(now * 14) + 1) / 2
            mw = r * 0.30
            depth = r * (0.10 + 0.18 * open_amount)
            top = cy + r * 0.28
            c.create_arc(cx - mw, top - depth, cx + mw, top + depth,
                         start=180, extent=180, style=tk.PIESLICE,
                         fill=MOUTH_INSIDE, outline=FEATURE_COLOR, width=3)
        else:
            # A big, warm smile.
            c.create_arc(cx - r * 0.45, cy - r * 0.25, cx + r * 0.45, cy + r * 0.50,
                         start=200, extent=140, style=tk.ARC,
                         outline=FEATURE_COLOR, width=6)


class WhoScreen:
    """The first screen: pick your name, or add yourself if you are new."""

    def __init__(self, root: tk.Tk, memory: Memory, on_chosen):
        self.memory = memory
        self.on_chosen = on_chosen  # called with (user_id, name, is_new)

        root.title("Pip - Elder AI Assistant")
        root.geometry("800x750")
        root.configure(bg=BG_COLOR)

        self.frame = tk.Frame(root, bg=BG_COLOR)
        self.frame.pack(fill=tk.BOTH, expand=True, padx=20, pady=10)
        PipFace(self.frame).canvas.pack(fill=tk.X)
        tk.Label(self.frame, text="Hello! Who is talking?", bg=BG_COLOR, fg=FG_COLOR,
                 font=FONT_TITLE).pack(pady=(10, 20))

        # One button for each person Pip already knows
        users = memory.users()
        names = tk.Frame(self.frame, bg=BG_COLOR)
        names.pack()
        for i, (user_id, name) in enumerate(users):
            tk.Button(
                names, text=name, width=16, wraplength=180,
                command=lambda u=user_id, n=name: self.choose(u, n, False),
                **BUTTON_STYLE,
            ).grid(row=i // 3, column=i % 3, padx=6, pady=6, ipady=8, sticky="nsew")

        tk.Label(self.frame, text="New here? Type your name:" if users else "Type your name:",
                 bg=BG_COLOR, fg=FG_COLOR, font=FONT).pack(pady=(25, 5))
        row = tk.Frame(self.frame, bg=BG_COLOR)
        row.pack()
        self.entry = tk.Entry(row, bg=INPUT_BG, fg=FG_COLOR, insertbackground=FG_COLOR,
                              font=FONT, relief=tk.FLAT, width=24)
        self.entry.pack(side=tk.LEFT, ipady=8, padx=(0, 5))
        self.entry.bind("<Return>", lambda _e: self.add_person())
        self.entry.focus_set()
        tk.Button(row, text="Start", command=self.add_person, **BUTTON_STYLE).pack(side=tk.LEFT)

        self.message = tk.Label(self.frame, bg=BG_COLOR, fg=FG_COLOR, font=FONT, wraplength=700)
        self.message.pack(pady=15)

    def add_person(self):
        name = " ".join(self.entry.get().split())
        if not name:
            return
        if len(name) > 40:
            self.message.configure(text="That name is a little long. Please type a shorter one.")
            return
        user_id = self.memory.add_user(name)
        if user_id is None:
            self.message.configure(
                text=f"I already know someone called {name}. If that is you, click your name "
                     "above. If not, please add your last name."
            )
            return
        self.choose(user_id, name, True)

    def choose(self, user_id: int, name: str, is_new: bool):
        self.frame.destroy()
        self.on_chosen(user_id, name, is_new)


class ChatWindow:
    """Pip's face on top, the current conversation turn below, input at the bottom."""

    def __init__(self, root: tk.Tk, chat: OllamaChat, memory: Memory,
                 user_id: int, name: str, is_new: bool):
        self.root = root
        self.chat = chat
        self.memory = memory
        self.user_id = user_id
        self.name = name
        self.events = queue.Queue()  # messages from the worker thread to the UI
        self.busy = False
        # While updating a fact, the function that handles the next message.
        self.next_step = None

        root.title(f"Pip - Elder AI Assistant ({chat.model})")
        root.geometry("800x750")
        root.configure(bg=BG_COLOR)

        # Pip's animated face
        self.face = PipFace(root)
        self.face.canvas.pack(fill=tk.X, padx=10, pady=(10, 0))

        # Input row (packed before the chat so it always stays visible)
        input_frame = tk.Frame(root, bg=BG_COLOR)
        input_frame.pack(side=tk.BOTTOM, fill=tk.X, padx=10, pady=(5, 10))

        self.entry = tk.Entry(
            input_frame,
            bg=INPUT_BG,
            fg=FG_COLOR,
            insertbackground=FG_COLOR,
            font=FONT,
            relief=tk.FLAT,
        )
        self.entry.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=8, padx=(0, 5))
        self.entry.bind("<Return>", lambda _e: self.send())
        self.entry.focus_set()

        self.send_button = tk.Button(input_frame, text="Send", command=self.send, **BUTTON_STYLE)
        self.send_button.pack(side=tk.LEFT, padx=(0, 5))
        tk.Button(input_frame, text="Clear", command=self.clear, **BUTTON_STYLE).pack(side=tk.LEFT)

        # Conversation area. It holds the whole conversation, but each new turn
        # is scrolled to the top so only the current one shows. Scroll up to
        # see earlier messages.
        self.history = scrolledtext.ScrolledText(
            root,
            wrap=tk.WORD,
            bg=BG_COLOR,
            fg=FG_COLOR,
            insertbackground=FG_COLOR,
            font=FONT,
            state=tk.DISABLED,
            borderwidth=0,
            highlightthickness=0,
            padx=10,
            pady=10,
        )
        self.history.pack(fill=tk.BOTH, expand=True, padx=10, pady=5)
        self.history.tag_configure("speaker", font=FONT_BOLD, foreground=FG_COLOR)
        self.history.tag_configure("text", font=FONT, foreground=FG_COLOR)
        self.history.bind("<Configure>", self.resize_spacer)
        self.reset_history()

        self.start_turn()
        if is_new:
            greeting = (
                f"Nice to meet you, {name}! I am Pip. If you want me to remember something "
                'for next time, start with "Remember that". For example: '
                '"Remember that I like gardening."'
            )
        else:
            greeting = f"Welcome back, {name}! How can I help you today?"
        self.append("Pip", greeting + "\n\n")
        self.root.after(50, self.process_events)

    # --- Conversation area helpers ---------------------------------------
    # An invisible "spacer" line sits at the very end of the text, about as tall
    # as the chat area. It lets the newest turn scroll all the way to the top
    # even when it is short, so the previous turn is hidden above it.
    def reset_history(self):
        self.history.configure(state=tk.NORMAL)
        self.history.delete("1.0", tk.END)
        self.history.insert(tk.END, "\n", "spacer_nl")
        self.history.insert(tk.END, "​", "spacer")
        self.history.configure(state=tk.DISABLED)

    def resize_spacer(self, event=None):
        height = self.history.winfo_height()
        self.history.tag_configure("spacer", spacing3=max(height - 40, 0))

    def start_turn(self):
        """Remember where the current turn starts so it can be shown at the top."""
        self.history.mark_set("turn_start", "spacer_nl.first")
        self.history.mark_gravity("turn_start", tk.LEFT)

    def show_current_turn(self):
        self.history.update_idletasks()
        self.history.yview("turn_start")

    def append(self, speaker: str | None, text: str):
        self.history.configure(state=tk.NORMAL)
        if speaker:
            self.history.insert("spacer_nl.first", f"{speaker}: ", "speaker")
        self.history.insert("spacer_nl.first", text, "text")
        self.history.configure(state=tk.DISABLED)

    def follow_reply(self):
        """Keep the newest words visible if the reply is longer than the window."""
        self.history.see("spacer_nl.first")

    def set_busy(self, busy: bool):
        self.busy = busy
        self.send_button.configure(state=tk.DISABLED if busy else tk.NORMAL)
        if not busy:
            self.face.talking = False

    # --- Actions ----------------------------------------------------------
    def send(self):
        text = self.entry.get().strip()
        if not text or self.busy:
            return
        self.entry.delete(0, tk.END)
        self.start_turn()
        self.append("You", text + "\n\n")
        if self.next_step:
            self.continue_update(text)
            return
        fact = fact_to_remember(text)
        if fact:
            self.remember(fact)
            return
        if wants_update(text):
            self.start_update()
            return
        self.append("Pip", "")
        self.show_current_turn()
        self.set_busy(True)
        threading.Thread(target=self.worker, args=(text,), daemon=True).start()

    def remember(self, fact: str):
        """Save a fact and tell Pip about it right away. The model is not needed."""
        try:
            self.memory.add_fact(self.user_id, fact)
            facts = self.memory.facts(self.user_id)
        except sqlite3.Error as exc:
            reply = f"I am sorry, I could not save that. [Error: {exc}]"
        else:
            self.chat.set_system_prompt(build_system_prompt(self.name, facts))
            reply = f'I will remember this: "{fact}"'
        self.say(reply)

    def say(self, reply: str):
        """Show a reply from Pip that did not come from the model."""
        self.append("Pip", reply + "\n\n")
        self.show_current_turn()

    # Updating a fact takes three messages: ask to update, pick a fact by its
    # number, then type the new version. The person picks the fact, not the
    # model, so the wrong one is never changed by a bad guess.
    def start_update(self):
        try:
            facts = self.memory.facts(self.user_id)
        except sqlite3.Error as exc:
            self.say(f"I am sorry, I could not read your facts. [Error: {exc}]")
            return
        if not facts:
            self.say("I have not saved anything about you yet. To save something, "
                     'start with "Remember that".')
            return
        lines = "\n".join(f"{i}. {fact}" for i, fact in enumerate(facts, 1))
        self.say(f"Here is what I know about you:\n\n{lines}\n\n"
                 'Which one should I change? Type its number, or type "cancel".')
        self.next_step = lambda text: self.pick_fact(facts, text)

    def continue_update(self, text: str):
        if text.lower().rstrip(".!") in ("cancel", "stop", "never mind", "nevermind"):
            self.next_step = None
            self.say("Okay, I did not change anything.")
        else:
            self.next_step(text)

    def pick_fact(self, facts: list[str], text: str):
        match = re.fullmatch(r"(?:number\s*)?([0-9]+)\.?", text, re.IGNORECASE)
        number = int(match.group(1)) if match else 0
        if not 1 <= number <= len(facts):
            self.say(f"Please type a number from 1 to {len(facts)}, "
                     'or type "cancel" to stop.')
            return
        old = facts[number - 1]
        self.say(f'Right now I have: "{old}"\n\n'
                 'What should it say instead? Type the whole new sentence, or type "cancel".')
        self.next_step = lambda new: self.change_fact(old, new)

    def change_fact(self, old: str, text: str):
        self.next_step = None
        new = fact_to_remember(text) or text.rstrip(".!?").strip()
        if not new:
            self.say("That was empty, so I did not change anything.")
            return
        try:
            self.memory.update_fact(self.user_id, old, new)
            facts = self.memory.facts(self.user_id)
        except sqlite3.Error as exc:
            self.say(f"I am sorry, I could not change that. [Error: {exc}]")
            return
        self.chat.set_system_prompt(build_system_prompt(self.name, facts))
        reply = f'Done! I changed "{old}" to "{new}".'
        # Put the change in the conversation too, so the model does not go by
        # older messages that still mention the old fact.
        self.chat.messages += [
            {"role": "user", "content": f'Change "{old}" to "{new}".'},
            {"role": "assistant", "content": reply},
        ]
        self.say(reply)

    def clear(self):
        if self.busy:
            return
        self.next_step = None
        self.chat.reset()
        self.reset_history()
        self.start_turn()
        self.append("Pip", "Let's start fresh. How can I help you?\n\n")
        self.show_current_turn()

    def worker(self, text: str):
        """Runs in a background thread so the window never freezes."""
        try:
            for piece in self.chat.stream_reply(text):
                self.events.put(("text", piece))
        except requests.exceptions.ConnectionError:
            self.chat.messages.pop()  # drop the unanswered user message
            self.events.put((
                "text",
                "[Could not reach the local model. Is Ollama running? "
                "Try `ollama serve` in a terminal.]",
            ))
        except Exception as exc:  # show any other problem in the chat window
            if self.chat.messages[-1]["role"] == "user":
                self.chat.messages.pop()
            self.events.put(("text", f"[Error: {exc}]"))
        finally:
            self.events.put(("done", None))

    def process_events(self):
        """Move text from the worker thread into the window (Tk is not thread-safe)."""
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == "text":
                    self.face.talking = True
                    self.append(None, value)
                    self.follow_reply()
                elif kind == "done":
                    self.append(None, "\n\n")
                    self.set_busy(False)
        except queue.Empty:
            pass
        self.root.after(50, self.process_events)


def main():
    root = tk.Tk()
    memory = Memory(DB_PATH)

    def start_chat(user_id: int, name: str, is_new: bool):
        prompt = build_system_prompt(name, memory.facts(user_id))
        chat = OllamaChat(MODEL_NAME, OLLAMA_URL, prompt)
        ChatWindow(root, chat, memory, user_id, name, is_new)

    WhoScreen(root, memory, start_chat)
    root.mainloop()


if __name__ == "__main__":
    main()
