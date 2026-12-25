"""Native desktop interface. All recall and storage stay inside the existing boundary."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import io
import queue
import re
import threading
import tkinter as tk
from tkinter import messagebox, simpledialog

from . import chats, cli, reference

BG = "#212121"
SIDE = "#171717"
PANEL = "#303030"
TEXT = "#ececec"
MUTED = "#a5a5a5"
ACCENT = "#10a37f"
FONT = ("Sans", 11)


def restore_session(saved):
    session = cli.ChatSession()
    context = saved.get("context", {})
    session.courses = [code for code in context.get("courses", [])
                       if isinstance(code, str) and re.fullmatch(r"[a-z]{2,6}\d{3}[a-z]?", code)]
    question = context.get("last_course_question")
    session.last_course_question = question[:1000] if isinstance(question, str) else None
    session.history = cli.advice.recent_conversation(context.get("conversation_history", []))
    # A confirmation is never resumed after application restart.
    return session


def session_context(session):
    return {"courses": list(session.courses),
            "last_course_question": session.last_course_question,
            "conversation_history": cli.advice.recent_conversation(session.history)}


def answer(store, conf, session, question, args):
    output = io.StringIO()
    previous = session.last_report
    session.respond(store, conf, question, context=args.context,
                    learn=not args.no_learn, stream=output)
    text = output.getvalue().strip()
    if text.startswith("Solus\n"):
        text = text[len("Solus\n"):].strip()
    details = ""
    if session.last_report is not None and session.last_report is not previous:
        report = session.last_report
        if report.get("evidence"):
            # Keep source paths in the expandable details, not the main answer.
            text = "\n".join(line for line in text.splitlines()
                             if not line.startswith("[Sources](")).strip()
        if report.get("limits", {}).get("reason") != "conversation":
            expanded = io.StringIO()
            cli.display(report, expanded, details=True)
            details = expanded.getvalue().strip()
    return text or "No response.", details


class App:
    def __init__(self, root, store, conf, args):
        self.root, self.store, self.conf, self.args = root, store, conf, args
        self.active = None
        self.sessions = {}
        self.pending = None
        self.expanded = set()
        self.events = queue.Queue()
        self.rows = []
        self.root.title("Solus")
        self.root.geometry("1120x760")
        self.root.minsize(720, 480)
        self.root.configure(bg=BG)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.columnconfigure(1, weight=1)
        self.root.rowconfigure(0, weight=1)
        sidebar = tk.Frame(root, bg=SIDE, width=260, padx=14, pady=18)
        sidebar.grid(row=0, column=0, sticky="nsew")
        sidebar.grid_propagate(False)
        sidebar.columnconfigure(0, weight=1)
        sidebar.rowconfigure(3, weight=1)
        tk.Label(sidebar, text="Solus", font=("Sans", 19, "bold"), bg=SIDE,
                 fg=TEXT, anchor="w").grid(row=0, column=0, sticky="ew")
        self.button(sidebar, "+  New chat", self.new_chat, bg=PANEL).grid(
            row=1, column=0, sticky="ew", pady=(22, 20))
        tk.Label(sidebar, text="YOUR CHATS", font=("Sans", 9, "bold"),
                 bg=SIDE, fg=MUTED, anchor="w").grid(row=2, column=0, sticky="ew")
        listing = tk.Frame(sidebar, bg=SIDE)
        listing.grid(row=3, column=0, sticky="nsew", pady=8)
        listing.rowconfigure(0, weight=1)
        listing.columnconfigure(0, weight=1)
        self.history = tk.Listbox(listing, bg=SIDE, fg=TEXT, selectbackground=PANEL,
                                  selectforeground=TEXT, highlightthickness=0,
                                  borderwidth=0, font=FONT, activestyle="none",
                                  exportselection=False)
        self.history.grid(row=0, column=0, sticky="nsew")
        sb = tk.Scrollbar(listing, command=self.history.yview)
        sb.grid(row=0, column=1, sticky="ns")
        self.history.configure(yscrollcommand=sb.set)
        self.history.bind("<<ListboxSelect>>", self.select_chat)
        self.button(sidebar, "Rename chat", self.rename).grid(row=4, column=0, sticky="ew")
        self.button(sidebar, "Delete chat", self.delete).grid(row=5, column=0, sticky="ew", pady=(5, 15))
        self.panel = None
        self.lookups = ThreadPoolExecutor(max_workers=1)
        self.button(sidebar, "Reference panel", self.open_reference).grid(
            row=6, column=0, sticky="ew", pady=(0, 10))
        tk.Label(sidebar, text="Local history · private vault", bg=SIDE, fg=MUTED,
                 font=("Sans", 9)).grid(row=7, column=0, sticky="w")

        main = tk.Frame(root, bg=BG, padx=32, pady=18)
        main.grid(row=0, column=1, sticky="nsew")
        main.columnconfigure(0, weight=1)
        main.rowconfigure(2, weight=1)
        self.title = tk.Label(main, text="New chat", font=("Sans", 15, "bold"),
                              bg=BG, fg=TEXT, anchor="w")
        self.title.grid(row=0, column=0, sticky="ew")
        self.status = tk.StringVar(value="Local assistant")
        tk.Label(main, textvariable=self.status, bg=BG, fg=MUTED,
                 anchor="w", font=("Sans", 10)).grid(row=1, column=0, sticky="ew", pady=(5, 12))
        area = tk.Frame(main, bg=BG)
        area.grid(row=2, column=0, sticky="nsew")
        area.columnconfigure(0, weight=1)
        area.rowconfigure(0, weight=1)
        self.transcript = tk.Text(area, bg=BG, fg=TEXT, font=FONT, wrap="word",
                                  borderwidth=0, highlightthickness=0,
                                  padx=12, pady=14, spacing1=3, spacing3=4,
                                  selectbackground="#49565b", state="disabled")
        self.transcript.grid(row=0, column=0, sticky="nsew")
        scrollbar = tk.Scrollbar(area, command=self.transcript.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.transcript.configure(yscrollcommand=scrollbar.set)
        self.transcript.tag_configure("speaker", font=("Sans", 10, "bold"), foreground=MUTED,
                                      spacing1=12, spacing3=5)
        self.transcript.tag_configure("user", background=PANEL, lmargin1=24, lmargin2=24,
                                      rmargin=10, spacing1=8, spacing3=8)
        self.transcript.tag_configure("assistant", lmargin1=6, lmargin2=6, rmargin=14)
        self.transcript.tag_configure("details", foreground=MUTED, font=("Sans", 10))
        self.transcript.tag_configure("link", foreground="#69d7b8", underline=True)
        self.transcript.tag_configure("empty", justify="center", font=("Sans", 20, "bold"),
                                      spacing1=80)
        composer = tk.Frame(main, bg=PANEL, padx=12, pady=10)
        composer.grid(row=3, column=0, sticky="ew", pady=(14, 6))
        composer.columnconfigure(0, weight=1)
        self.entry = tk.Text(composer, height=3, wrap="word", font=FONT, bg=PANEL,
                             fg=TEXT, insertbackground=TEXT, relief="flat",
                             highlightthickness=0)
        self.entry.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self.entry.bind("<Return>", self.enter)
        self.send_button = self.button(composer, "Send  ↑", self.send, bg=ACCENT, fg="#ffffff")
        self.send_button.grid(row=0, column=1, sticky="se")
        tk.Label(main, text="Enter to send · Shift+Enter for a new line",
                 bg=BG, fg=MUTED, font=("Sans", 9)).grid(row=4, column=0)
        self.root.bind("<Control-n>", lambda _event: self.new_chat())
        self.reload_sidebar()
        if self.rows:
            self.open_chat(self.rows[0]["id"])
        else:
            self.new_chat()
        self.entry.focus_set()
        self.root.after(100, self.poll)

    @staticmethod
    def button(parent, text, command, bg=SIDE, fg=TEXT):
        return tk.Button(parent, text=text, command=command, bg=bg, fg=fg,
                         activebackground="#414141", activeforeground=TEXT,
                         font=FONT, relief="flat", borderwidth=0, padx=12, pady=9,
                         cursor="hand2")

    def open_reference(self):
        if self.panel is not None and self.panel.winfo_exists():
            self.panel.deiconify()
            return
        win = self.panel = tk.Toplevel(self.root, bg=BG)
        win.title("Solus · Reference")
        win.geometry("650x640")
        state = reference.Selection()
        bar = tk.Frame(win, bg=SIDE, padx=12, pady=10)
        bar.pack(fill="x")
        title = tk.Label(bar, text="Waiting for Rust in VS Code", bg=SIDE,
                         fg=TEXT, font=("Sans", 13, "bold"))
        title.pack(side="left")
        link = tk.StringVar()
        tk.Entry(win, textvariable=link, state="readonly", readonlybackground=PANEL,
                 fg=TEXT, relief="flat", font=FONT).pack(fill="x", padx=18, pady=12)
        body = tk.Text(win, bg=BG, fg=TEXT, font=FONT, wrap="word", relief="flat",
                       padx=18, pady=10, spacing3=6, state="disabled")
        results = queue.Queue()

        def render(text):
            body.configure(state="normal")
            body.delete("1.0", "end")
            body.insert("1.0", text)
            body.configure(state="disabled")

        def toggle():
            state.pinned = not state.pinned
            pin.configure(text="Resume" if state.pinned else "Pin")

        pin = self.button(bar, "Pin", toggle, bg=PANEL)
        pin.pack(side="right")
        footer = tk.Frame(win, bg=SIDE)
        footer.pack(side="bottom", fill="x")
        body.pack(fill="both", expand=True)
        generation = 0
        future = None

        def lookup(topic, serial):
            try:
                text = reference.excerpts(self.store, self.conf["roots"], topic)
            except (OSError, ValueError, KeyError, TypeError):
                text = "Notes unavailable. Check the Solus index."
            results.put((serial, text))

        def change(topic):
            nonlocal generation, future
            if not state.update(topic):
                return
            generation += 1
            if future:
                future.cancel()
            if topic is None:
                title.configure(text="Waiting for Rust in VS Code")
                link.set("")
                render("Open a Rust file or try a sample below.")
                return
            name, _, path = reference.TOPICS[topic]
            title.configure(text=name)
            link.set("https://doc.rust-lang.org/" + path)
            render("Looking up notes…")
            future = self.lookups.submit(lookup, topic, generation)

        def sample(topic):
            state.pinned = False
            change(topic)
            toggle()

        for label, topic in (("Try trees", "trees"), ("Try E0382", "E0382"),
                             ("Try E0502", "E0502")):
            self.button(footer, label, lambda t=topic: sample(t)).pack(side="left")

        def poll():
            if not state.pinned:
                change(reference.signal())
            while not results.empty():
                serial, text = results.get_nowait()
                if generation == serial:
                    render(text)
            win.after(500, poll)

        render("Move this panel to your second monitor. Open a Rust file or try a sample below.")
        poll()

    def reload_sidebar(self):
        self.rows = chats.list_chats(self.store)
        self.history.delete(0, "end")
        for i, row in enumerate(self.rows):
            self.history.insert("end", row["title"])
            if row["id"] == self.active:
                self.history.selection_set(i)
                self.history.see(i)

    def new_chat(self):
        try:
            self.open_chat(chats.create_chat(self.store))
        except (OSError, ValueError, RuntimeError):
            messagebox.showerror("Solus", "Could not create a chat.", parent=self.root)

    def select_chat(self, _event):
        selection = self.history.curselection()
        if selection and self.rows[selection[0]]["id"] != self.active:
            self.open_chat(self.rows[selection[0]]["id"])

    def open_chat(self, identifier):
        try:
            row = chats.get_chat(self.store, identifier)
            self.active = identifier
            if identifier not in self.sessions:
                self.sessions[identifier] = restore_session(row)
            self.reload_sidebar()
            self.render(row)
        except (OSError, ValueError, RuntimeError):
            messagebox.showerror("Solus", "This chat could not be opened.", parent=self.root)

    def render(self, row=None, *, bottom=True):
        row = row or chats.get_chat(self.store, self.active)
        self.title.configure(text=row["title"])
        self.transcript.configure(state="normal")
        self.transcript.delete("1.0", "end")
        if not row["messages"]:
            self.transcript.insert("end", "What can I help with?\n", "empty")
        for message in row["messages"]:
            user = message["role"] == "user"
            self.transcript.insert("end", ("You" if user else "Solus") + "\n", "speaker")
            self.transcript.insert("end", cli.safe_value(message["text"]) + "\n", "user" if user else "assistant")
            if message.get("details"):
                key = (row["id"], message["turn"])
                tag = "source_" + message["turn"]
                self.transcript.insert("end", ("Hide details" if key in self.expanded else
                                               "Sources & details") + "\n", ("link", tag))
                self.transcript.tag_bind(tag, "<Button-1>", lambda _event, k=key: self.toggle(k))
                if key in self.expanded:
                    self.transcript.insert("end", cli.safe_value(message["details"]) + "\n", "details")
            self.transcript.insert("end", "\n")
        if self.pending and self.pending[0] == row["id"]:
            self.transcript.insert("end", "Solus is working…\n", "details")
        elif row["messages"] and row["messages"][-1]["role"] == "user":
            self.transcript.insert("end", "Previous response was interrupted.\n", "details")
        self.transcript.configure(state="disabled")
        if bottom:
            self.transcript.see("end")

    def toggle(self, key):
        position = self.transcript.yview()[0]
        if key in self.expanded:
            self.expanded.remove(key)
        else:
            self.expanded.add(key)
        self.render(bottom=False)
        self.transcript.yview_moveto(position)

    def rename(self):
        if not self.active:
            return
        title = simpledialog.askstring("Rename chat", "Conversation name:",
                                       initialvalue=chats.get_chat(self.store, self.active)["title"],
                                       parent=self.root)
        if title and title.strip():
            try:
                chats.rename_chat(self.store, self.active, title)
                self.reload_sidebar()
                self.render()
            except (OSError, ValueError, RuntimeError):
                messagebox.showerror("Solus", "Could not rename this chat.", parent=self.root)

    def delete(self):
        identifier = self.active
        if not identifier:
            return
        if self.pending and self.pending[0] == identifier:
            messagebox.showinfo("Solus", "This chat has a response in progress.", parent=self.root)
            return
        if not messagebox.askyesno("Delete chat", "Delete this conversation? Saved memories and evidence traces are separate and will remain.",
                                   parent=self.root):
            return
        try:
            chats.delete_chat(self.store, identifier)
            self.sessions.pop(identifier, None)
            self.expanded = {key for key in self.expanded if key[0] != identifier}
            self.active = None
            self.reload_sidebar()
            if self.rows:
                self.open_chat(self.rows[0]["id"])
            else:
                self.new_chat()
        except (OSError, ValueError, RuntimeError):
            messagebox.showerror("Solus", "Could not delete this chat.", parent=self.root)

    def enter(self, event):
        if event.state & 1:  # Shift
            return None
        self.send()
        return "break"

    def send(self):
        if self.pending or not self.active:
            return
        text = self.entry.get("1.0", "end-1c").strip()
        if not text:
            return
        identifier = self.active
        try:
            turn = chats.append_user(self.store, identifier, text)
        except (OSError, ValueError, RuntimeError) as exc:
            messagebox.showerror("Solus", cli.safe_value(str(exc)), parent=self.root)
            return
        session = self.sessions[identifier]
        self.pending = (identifier, turn)
        self.entry.delete("1.0", "end")
        self.send_button.configure(state="disabled")
        self.status.set("Generating a response…")
        self.reload_sidebar()
        self.render()

        def work():
            try:
                try:
                    reply, details = answer(self.store, self.conf, session, text, self.args)
                except Exception:
                    reply, details = "Could not complete the response. Try again or check the terminal diagnostics.", ""
                chats.append_reply(self.store, identifier, turn, reply, details, session_context(session))
                error = False
            except Exception:
                error = True
            self.events.put((identifier, error))

        threading.Thread(target=work, daemon=True, name="solus-desktop-answer").start()

    def poll(self):
        try:
            identifier, error = self.events.get_nowait()
        except queue.Empty:
            pass
        else:
            self.pending = None
            self.send_button.configure(state="normal")
            self.status.set("Could not save response" if error else "Local assistant")
            self.reload_sidebar()
            if self.active == identifier:
                self.render()
        self.root.after(100, self.poll)

    def close(self):
        if self.pending:
            messagebox.showinfo("Solus", "A response is in progress. Close after it finishes.", parent=self.root)
            return
        self.lookups.shutdown(cancel_futures=True)
        self.root.destroy()


def run(store, conf, args):
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        raise ValueError("Cannot open desktop display; run solus gui in your graphical session") from exc
    stop = threading.Event()
    scanner = threading.Thread(target=cli.scan_loop, args=(store, conf, stop),
                               daemon=True, name="solus-desktop-scan")
    scanner.start()
    try:
        App(root, store, conf, args)
        root.mainloop()
    finally:
        stop.set()
        scanner.join()
