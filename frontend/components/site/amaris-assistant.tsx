"use client";

import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent,
} from "react";
import { ArrowLeft, BookOpen, Bot, CalendarDays, MessageCircle, Mic, Send, Sparkles, Video, Volume2, X } from "lucide-react";
import { getCurriculumTopics } from "@/lib/school-curriculum.mjs";
import { rankedEnglishVoices, selectEnglishVoice } from "@/lib/speech-voices";

import { AssistantOnboarding, type AssistantState, type AssistantTurn, type AssistantDiscovery } from "./assistant-onboarding";

function chatMessages(turns: AssistantTurn[]): ChatMessage[] {
  return turns.flatMap((turn) => [
    { id: `${turn.id}-q`, role: "user", text: turn.question },
    { id: `${turn.id}-a`, role: "assistant", text: turn.answer, actions: turn.actions, discovery: turn.discovery },
  ]);
}

type ChatMessage = {
  id: string;
  role: "assistant" | "user";
  text: string;
  actions?: string[];
  discovery?: AssistantDiscovery;
};

type AssistantMode = "chat" | "voice";

type SpeechRecognitionEventLike = {
  resultIndex: number;
  results: ArrayLike<{
    0: { transcript: string };
    isFinal: boolean;
  }>;
};

type SpeechRecognitionErrorEventLike = {
  error?: string;
};

type SpeechRecognitionLike = {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  onstart: (() => void) | null;
  onend: (() => void) | null;
  onresult: ((event: SpeechRecognitionEventLike) => void) | null;
  onerror: ((event: SpeechRecognitionErrorEventLike) => void) | null;
  start: () => void;
  stop: () => void;
};

type SpeechRecognitionConstructor = new () => SpeechRecognitionLike;

const welcome: ChatMessage = {
  id: "welcome",
  role: "assistant",
  text: "Hello. I’m Amaris Assistant. Ask me about courses, registration, pricing, payments, or information published on the Amaris Mathematics Academy website.",
};

const STUDENT_ACTIONS = [
  { id: "live-class", href: "/book-online-live-class", label: "Book online class", Icon: CalendarDays },
  { id: "video-request", href: "/request-a-video", label: "Request a video", Icon: Video },
  { id: "course-catalogue", href: "/courses", label: "Buy a course", Icon: BookOpen },
] as const;

function DiscoveryAnswer({ message }: { message: ChatMessage }) {
  const discovery = message.discovery;
  if (discovery?.kind === "courses") {
    return <div>{message.text.split("\n").map((line, index) => {
      const match = /^(.+) \| (\/courses\/[a-zA-Z0-9_-]{1,200})$/.exec(line);
      return <div key={index} className={index ? "mt-2" : undefined}>{match
        ? <a className="inline-flex min-h-11 items-center text-[#1f5bbd] underline" href={match[2]}>{match[1]}</a>
        : line}</div>;
    })}</div>;
  }
  if (discovery?.kind !== "topics" || discovery.programme === "ncv") return message.text;
  const programme = discovery.programme || "caps";
  const subjects = [
    ["mathematics", "Mathematics"],
    ["mathematical_literacy", "Mathematical Literacy"],
  ] as const;
  return <div>
    <p>{message.text}</p>
    {subjects.filter(([id]) => !discovery.subject || discovery.subject === id).map(([id, label]) => {
      const groups = getCurriculumTopics(programme, id, discovery.level);
      if (!groups.length) return null;
      const programmeLabel = discovery.programme ? discovery.programme.toUpperCase() : "CAPS / IEB";
      return <details key={id} open className="mt-3 rounded-lg border border-[#dce4ef] px-3 py-2">
        <summary className="cursor-pointer font-semibold">{programmeLabel} {label}</summary>
        {groups.map(({ title, chapters }) => <div key={title} className="mt-3">
          <p className="font-semibold">{title}</p>
          <ul className="list-disc pl-4">{chapters.map((chapter) => <li key={chapter}>{chapter}</li>)}</ul>
        </div>)}
      </details>;
    })}
  </div>;
}

function StudentActionLinks({ ids, suggested = false }: { ids?: string[]; suggested?: boolean }) {
  const actions = suggested
    ? STUDENT_ACTIONS.filter((action) => Array.isArray(ids) && ids.includes(action.id))
    : STUDENT_ACTIONS;
  if (!actions.length) return null;
  return (
    <nav
      aria-label={suggested ? "Suggested next steps" : "Student actions"}
      className={suggested ? "mt-2 flex flex-wrap gap-1.5" : "grid shrink-0 grid-cols-3 gap-1 border-b border-[#dce4ef] px-3 py-2"}
    >
      {actions.map(({ id, href, label, Icon }) => (
        <a
          key={id}
          href={href}
          className="inline-flex min-h-11 min-w-0 items-center justify-center gap-1 rounded-lg border border-[#cdd8e7] px-1.5 py-1.5 text-center text-xs font-semibold leading-tight text-[#15396b] hover:bg-[#edf3ff] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#1f5bbd]"
        >
          <Icon className="size-3.5 shrink-0" aria-hidden="true" />
          {label}
        </a>
      ))}
    </nav>
  );
}

function getSpeechRecognition(): SpeechRecognitionConstructor | null {
  if (typeof window === "undefined") return null;

  const browserWindow = window as typeof window & {
    SpeechRecognition?: SpeechRecognitionConstructor;
    webkitSpeechRecognition?: SpeechRecognitionConstructor;
  };

  return browserWindow.SpeechRecognition ?? browserWindow.webkitSpeechRecognition ?? null;
}

export function AmarisAssistant({ initialOpen = false }: { initialOpen?: boolean } = {}) {
  const [open, setOpen] = useState(initialOpen);
  const [profile, setProfile] = useState<AssistantState | null>(null);
  const [access, setAccess] = useState<"loading" | "signed-out" | "error" | "loaded">("loading");
  const [reload, setReload] = useState(0);
  const [older, setOlder] = useState<string | null>(null);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [chatError, setChatError] = useState("");
  const request = useRef<{ message: string; key: string } | null>(null);
  const life = useRef<AbortController | null>(null);
  const sending = useRef(false);
  const keepScroll = useRef(false);
  const [mode, setMode] = useState<AssistantMode | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([welcome]);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [listening, setListening] = useState(false);
  const [voiceSupported, setVoiceSupported] = useState(true);
  const [voiceError, setVoiceError] = useState("");
  const [availableVoices, setAvailableVoices] = useState<SpeechSynthesisVoice[]>([]);
  const [voiceURI, setVoiceURI] = useState("automatic");
  const endRef = useRef<HTMLDivElement>(null);
  const recognitionRef = useRef<SpeechRecognitionLike | null>(null);

  useEffect(() => {
    const synthesis = window.speechSynthesis;
    const loadVoices = () => {
      if (synthesis) setAvailableVoices(rankedEnglishVoices(synthesis.getVoices()));
    };
    loadVoices();
    synthesis?.addEventListener("voiceschanged", loadVoices);
    return () => {
      recognitionRef.current?.stop();
      synthesis?.removeEventListener("voiceschanged", loadVoices);
      synthesis?.cancel();
    };
  }, []);

  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    life.current = controller;
    async function load() {
      try {
        const response = await fetch("/api/assistant", { cache: "no-store", signal: controller.signal });
        if (controller.signal.aborted) return;
        if (response.status === 401) {
          setAccess("signed-out");
          return;
        }
        if (!response.ok) throw new Error();
        const data = await response.json() as AssistantState;
        if (controller.signal.aborted) return;
        setProfile(data);
        setMessages([welcome, ...chatMessages(data.turns)]);
        setOlder(data.older);
        if (data.ready && data.turns.length) setMode("chat");
        setAccess("loaded");
      } catch {
        if (!controller.signal.aborted) setAccess("error");
      }
    }
    void load();
    return () => controller.abort();
  }, [open, reload]);

  useEffect(() => {
    if (keepScroll.current) {
      keepScroll.current = false;
    } else if (open) {
      endRef.current?.scrollIntoView({ block: "nearest" });
    }
  }, [messages, open, busy, mode]);

  function refresh() {
    setAccess("loading");
    setMode(null);
    setProfile(null);
    setMessages([welcome]);
    setReload((value) => value + 1);
  }

  const close = useCallback(() => {
    life.current?.abort();
    window.speechSynthesis?.cancel();
    const recognition = recognitionRef.current;
    if (recognition) {
      recognition.onresult = null;
      recognition.stop();
    }
    sending.current = false;
    request.current = null;
    setBusy(false);
    setListening(false);
    setLoadingOlder(false);
    setAccess("loading");
    setProfile(null);
    setMode(null);
    setMessages([welcome]);
    setOlder(null);
    setDraft("");
    setChatError("");
    setOpen(false);
  }, []);

  useEffect(() => {
    // Clear private content before browser history can restore this page.
    window.addEventListener("pagehide", close);
    return () => window.removeEventListener("pagehide", close);
  }, [close]);

  async function loadOlder() {
    if (!older || loadingOlder) return;
    const signal = life.current?.signal;
    setLoadingOlder(true);
    setChatError("");
    try {
      const response = await fetch(`/api/assistant?before=${encodeURIComponent(older)}`, { cache: "no-store", signal });
      if (signal?.aborted) return;
      if (response.status === 401 || response.status === 403) {
        refresh();
        return;
      }
      if (!response.ok) throw new Error();
      const data = await response.json() as AssistantState;
      if (signal?.aborted) return;
      if (!data.ready || profile?.email !== data.email) {
        refresh();
        return;
      }
      keepScroll.current = true;
      setMessages((current) => [welcome, ...chatMessages(data.turns), ...current.slice(1)]);
      setOlder(data.older);
    } catch {
      if (!signal?.aborted) setChatError("Could not load older messages. Please try again.");
    } finally {
      if (!signal?.aborted) setLoadingOlder(false);
    }
  }

  function speak(text: string) {
    if (mode !== "voice" || typeof window === "undefined" || !("speechSynthesis" in window)) {
      return;
    }

    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(text);
    const selected = selectEnglishVoice(
      window.speechSynthesis.getVoices(),
      voiceURI === "automatic" ? null : voiceURI,
    );
    if (selected) utterance.voice = selected;
    utterance.lang = selected?.lang ?? "en-ZA";
    utterance.rate = 0.95;
    utterance.pitch = 1;
    utterance.volume = 1;
    utterance.onerror = (event) => {
      if (event.error !== "canceled" && event.error !== "interrupted") {
        setVoiceError("Voice playback is unavailable on this device. The written answer is still visible.");
      }
    };
    window.speechSynthesis.speak(utterance);
  }

  async function sendMessage(messageOverride?: string) {
    const message = (messageOverride ?? draft).trim();
    if (!profile?.ready || !message || message.length > 1200 || sending.current) return;
    const signal = life.current?.signal;
    if (!signal || signal.aborted) return;

    if (request.current?.message !== message) request.current = { message, key: crypto.randomUUID() };
    sending.current = true;
    setBusy(true);
    setChatError("");
    setVoiceError("");
    try {
      const response = await fetch("/api/assistant", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ message, request_id: request.current.key }),
        signal,
      });
      if (signal.aborted) return;
      if (response.status === 401 || response.status === 403) {
        setDraft("");
        request.current = null;
        refresh();
        return;
      }
      const payload = await response.json() as { turn?: AssistantTurn; detail?: string };
      if (signal.aborted) return;
      if (!response.ok || !payload.turn) {
        setChatError(payload.detail || "Could not save your message. Please try again.");
        return;
      }
      const turn = payload.turn;
      setMessages((current) => current.some((item) => item.id === `${turn.id}-q`) ? current : [...current, ...chatMessages([turn])]);
      setDraft("");
      request.current = null;
      speak(turn.answer);
    } catch {
      if (!signal.aborted) setChatError("Could not confirm your message was saved. Try sending it again.");
    } finally {
      if (life.current?.signal === signal) {
        sending.current = false;
        setBusy(false);
      }
    }
  }

  function startVoiceQuestion() {
    if (!profile?.ready || busy || listening) return;

    const SpeechRecognition = getSpeechRecognition();
    if (!SpeechRecognition) {
      setVoiceSupported(false);
      setVoiceError("Voice mode is not supported by this browser. Please choose chat mode.");
      return;
    }

    setVoiceError("");
    const recognition = new SpeechRecognition();
    recognition.lang = "en-ZA";
    recognition.continuous = false;
    recognition.interimResults = false;
    recognition.onstart = () => setListening(true);
    recognition.onend = () => setListening(false);
    recognition.onerror = (event) => {
      setListening(false);
      setVoiceError(
        event.error === "not-allowed"
          ? "Microphone permission was denied. Allow microphone access or choose chat mode."
          : "I could not hear that clearly. Please try the microphone again or choose chat mode.",
      );
    };
    recognition.onresult = (event) => {
      let transcript = "";
      for (let index = event.resultIndex; index < event.results.length; index += 1) {
        if (event.results[index]?.isFinal) {
          transcript += event.results[index]?.[0]?.transcript ?? "";
        }
      }

      const question = transcript.trim();
      if (!question) {
        setVoiceError("I could not hear a question. Please try again.");
        return;
      }

      setDraft(question);
      void sendMessage(question);
    };

    recognitionRef.current = recognition;

    try {
      recognition.start();
    } catch {
      setListening(false);
      setVoiceError("The microphone could not start. Please try again or choose chat mode.");
    }
  }

  function chooseMode(nextMode: AssistantMode) {
    window.speechSynthesis?.cancel();
    recognitionRef.current?.stop();
    setListening(false);
    setVoiceError("");
    setMode(nextMode);
  }

  function resetMode() {
    window.speechSynthesis?.cancel();
    recognitionRef.current?.stop();
    setListening(false);
    setVoiceError("");
    setMode(null);
  }

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void sendMessage();
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void sendMessage();
    }
  }

  return (
    <div className="fixed bottom-3 right-3 z-50 sm:bottom-7 sm:right-7">
      {open ? (
        <section
          id="amaris-assistant-panel"
          role="dialog"
          aria-label="Amaris Assistant"
          onKeyDown={(event) => { if (event.key === "Escape") close(); }}
          className="mb-3 flex h-[min(670px,78dvh)] w-[min(390px,calc(100vw-2rem))] flex-col overflow-hidden rounded-[1.75rem] border border-[#dce4ef] bg-white shadow-[0_28px_90px_rgba(7,21,45,.22)]"
        >
          <header className="flex items-center justify-between bg-[#07152d] px-5 py-4 text-white">
            <div className="flex items-center gap-3">
              <span className="grid size-10 place-items-center rounded-2xl bg-[#ffcc66] text-[#07152d]">
                <Bot className="size-5" aria-hidden="true" />
              </span>
              <div>
                <p className="font-semibold">Amaris Assistant</p>
                <p className="text-xs text-white/65">Answers from website information only</p>
              </div>
            </div>
            <button
              type="button"
              onClick={close}
              className="grid size-9 place-items-center rounded-full text-white/75 transition hover:bg-white/10 hover:text-white focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#ffcc66]"
              aria-label="Close Amaris Assistant"
            >
              <X className="size-5" />
            </button>
          </header>
          {access === "loaded" && profile?.ready && <StudentActionLinks />}

          {access === "loading" ? (
            <p role="status" className="p-5 text-sm text-[#526781]">Opening your private chat…</p>
          ) : access === "signed-out" ? (
            <div className="space-y-4 overflow-y-auto bg-[#f5f7fb] p-5 text-[#0a1b36]">
              <h2 className="text-lg font-bold">Sign in to Amaris Assistant</h2>
              <p className="text-sm">Use a verified Amaris account so only you can reopen your saved conversations.</p>
              <a href="/login?next=%2Fai-guide%3Fassistant%3Dopen" className="block rounded-xl bg-[#0b2a5b] px-4 py-3 text-center font-semibold text-white">Sign in</a>
              <a href="/register" className="block text-center text-sm font-semibold text-[#1f5bbd] underline">Create an Amaris account</a>
            </div>
          ) : access === "error" ? (
            <div className="space-y-4 p-5">
              <p role="alert" className="text-sm">Could not open your private chat.</p>
              <button type="button" onClick={refresh} className="min-h-11 rounded-xl bg-[#0b2a5b] px-4 text-white">Try again</button>
            </div>
          ) : profile && !profile.ready ? (
            <AssistantOnboarding profile={profile} onDone={refresh} />
          ) : mode === null ? (
            <div className="min-h-0 flex-1 overflow-y-auto bg-[#f5f7fb] p-5">
              <div className="mx-auto max-w-sm text-center">
                <span className="mx-auto grid size-14 place-items-center rounded-2xl bg-[#edf3ff] text-[#1f5bbd]">
                  <Sparkles className="size-6" aria-hidden="true" />
                </span>
                {profile?.ready && profile.first_name && (
                  <p className="mt-4 break-words text-sm font-semibold text-[#234776]">
                    Welcome, {[profile.first_name, profile.surname].filter(Boolean).join(" ")}.
                  </p>
                )}
                <h2 className="mt-2 text-xl font-semibold text-[#0a1b36]">How would you like to use Amaris Assistant?</h2>
                <p className="mt-2 text-sm leading-6 text-[#60708a]">
                  Choose chat to type your questions, or voice to speak and hear the answer.
                </p>
              </div>

              <div className="mt-6 grid gap-3" role="group" aria-label="Choose assistant mode">
                <button
                  type="button"
                  onClick={() => chooseMode("chat")}
                  className="flex items-center gap-4 rounded-2xl border border-[#cdd8e7] bg-white p-4 text-left transition hover:border-[#1f5bbd] hover:bg-[#f8fbff] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#1f5bbd]"
                >
                  <span className="grid size-11 shrink-0 place-items-center rounded-xl bg-[#edf3ff] text-[#1f5bbd]">
                    <MessageCircle className="size-5" aria-hidden="true" />
                  </span>
                  <span>
                    <span className="block font-semibold text-[#0a1b36]">Chat assistant</span>
                    <span className="mt-1 block text-sm text-[#60708a]">Type your question and read the response.</span>
                  </span>
                </button>

                <button
                  type="button"
                  onClick={() => chooseMode("voice")}
                  className="flex items-center gap-4 rounded-2xl border border-[#cdd8e7] bg-white p-4 text-left transition hover:border-[#1f5bbd] hover:bg-[#f8fbff] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#1f5bbd]"
                >
                  <span className="grid size-11 shrink-0 place-items-center rounded-xl bg-[#fff4d8] text-[#8a5a00]">
                    <Mic className="size-5" aria-hidden="true" />
                  </span>
                  <span>
                    <span className="block font-semibold text-[#0a1b36]">Voice assistant</span>
                    <span className="mt-1 block text-sm text-[#60708a]">Speak your question and hear the GPT response.</span>
                  </span>
                </button>
              </div>

              {!voiceSupported ? (
                <p className="mt-4 text-center text-xs leading-5 text-[#8a5a00]">
                  Voice mode depends on browser microphone and speech support. Chat mode remains available.
                </p>
              ) : null}
            </div>
          ) : (
            <>
              <div className="flex items-center justify-between border-b border-[#dce4ef] bg-white px-4 py-2.5">
                <button
                  type="button"
                  onClick={resetMode}
                  className="inline-flex items-center gap-1.5 rounded-lg px-2 py-1.5 text-xs font-semibold text-[#1f5bbd] hover:bg-[#edf3ff] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#1f5bbd]"
                >
                  <ArrowLeft className="size-3.5" aria-hidden="true" />
                  Change mode
                </button>
                <span className="text-xs font-semibold text-[#60708a]">
                  {mode === "voice" ? "Voice assistant" : "Chat assistant"}
                </span>
              </div>

                {profile?.ready && profile.first_name && (
                  <div className="space-y-1 border-b border-[#dce4ef] bg-white px-4 py-2">
                    <p className="break-words text-sm font-semibold text-[#234776]">
                      Welcome back, {[profile.first_name, profile.surname].filter(Boolean).join(" ")}.
                    </p>
                    <p className="text-xs text-[#526781]">To find a past discussion, ask what we discussed about a topic.</p>
                  </div>
                )}
              <div
                className="flex-1 space-y-3 overflow-y-auto bg-[#f5f7fb] p-4"
                aria-live="polite"
                aria-relevant="additions"
              >
                {older && <button type="button" onClick={() => void loadOlder()} disabled={loadingOlder} className="mx-auto block min-h-11 text-sm font-semibold text-[#1f5bbd]">
                  {loadingOlder ? "Loading…" : "Load older messages"}
                </button>}
                {messages.map((message) => (
                  <div
                    key={message.id}
                    className={message.role === "user" ? "flex justify-end" : "flex justify-start"}
                  >
                    <div
                      className={
                        message.role === "user"
                          ? "max-w-[85%] whitespace-pre-wrap [overflow-wrap:anywhere] rounded-2xl rounded-br-md bg-[#0b2a5b] px-4 py-3 text-sm leading-6 text-white"
                          : "max-w-[88%] whitespace-pre-wrap [overflow-wrap:anywhere] rounded-2xl rounded-bl-md border border-[#dce4ef] bg-white px-4 py-3 text-sm leading-6 text-[#0a1b36]"
                      }
                    >
                      <DiscoveryAnswer message={message} />
                      {message.role === "assistant" && <StudentActionLinks ids={message.actions} suggested />}
                    </div>
                  </div>
                ))}
                {busy ? (
                  <div className="flex justify-start">
                    <div className="rounded-2xl rounded-bl-md border border-[#dce4ef] bg-white px-4 py-3 text-sm text-[#60708a]">
                      Amaris Assistant is checking the website…
                    </div>
                  </div>
                ) : null}
                <div ref={endRef} />
              </div>

              {chatError && <p role="alert" className="shrink-0 px-4 py-2 text-xs text-[#9c2b20]">{chatError}</p>}
              {mode === "chat" ? (
                <form onSubmit={onSubmit} className="border-t border-[#dce4ef] bg-white p-4">
                  <label htmlFor="amaris-assistant-question" className="sr-only">
                    Ask Amaris Assistant
                  </label>
                  <div className="flex items-end gap-2 rounded-2xl border border-[#cdd8e7] bg-white p-2 focus-within:border-[#1f5bbd] focus-within:ring-2 focus-within:ring-[#1f5bbd]/15">
                    <textarea
                      id="amaris-assistant-question"
                      value={draft}
                      onChange={(event) => setDraft(event.target.value)}
                      onKeyDown={onKeyDown}
                      maxLength={1200}
                      rows={2}
                      disabled={busy}
                      placeholder="Ask about Amaris…"
                      className="min-h-12 flex-1 resize-none bg-transparent px-2 py-2 text-sm leading-5 text-[#0a1b36] outline-none placeholder:text-[#8a98aa]"
                    />
                    <button
                      type="submit"
                      disabled={busy || !draft.trim()}
                      className="grid size-11 shrink-0 place-items-center rounded-xl bg-[#ffcc66] text-[#07152d] transition hover:bg-[#ffd780] disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#1f5bbd]"
                      aria-label="Send question"
                    >
                      <Send className="size-4" />
                    </button>
                  </div>
                  <p className="mt-2 text-[11px] leading-4 text-[#6b7b90]">
                    Do not send passwords, card details, OTPs, or other secrets.
                  </p>
                </form>
              ) : (
                <div className="border-t border-[#dce4ef] bg-white p-4">
                  <label htmlFor="amaris-assistant-speaking-voice" className="mb-2 block text-xs font-semibold text-[#0b2a5b]">Speaking voice</label>
                  <select
                    id="amaris-assistant-speaking-voice"
                    value={availableVoices.some((voice) => voice.voiceURI === voiceURI) ? voiceURI : "automatic"}
                    onChange={(event) => {
                      window.speechSynthesis?.cancel();
                      setVoiceURI(event.target.value);
                    }}
                    className="mb-3 min-h-11 w-full rounded-xl border border-[#cdd8e7] bg-white px-3 text-sm text-[#0a1b36] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#1f5bbd]"
                  >
                    <option value="automatic">Best available English voice</option>
                    {availableVoices.map((voice) => <option key={voice.voiceURI} value={voice.voiceURI}>{voice.name} ({voice.lang})</option>)}
                  </select>
                  <div className="flex flex-col items-center text-center">
                    <button
                      type="button"
                      onClick={startVoiceQuestion}
                      disabled={busy || listening}
                      aria-label={listening ? "Listening for your question" : "Start voice question"}
                      className="grid size-14 place-items-center rounded-full bg-[#ffcc66] text-[#07152d] shadow-sm transition hover:bg-[#ffd780] disabled:cursor-not-allowed disabled:opacity-60 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#1f5bbd]"
                    >
                      {busy ? (
                        <Volume2 className="size-6" aria-hidden="true" />
                      ) : (
                        <Mic className="size-6" aria-hidden="true" />
                      )}
                    </button>
                    <p className="mt-2 text-sm font-semibold text-[#0a1b36]">
                      {busy
                        ? "Preparing the website-based answer…"
                        : listening
                          ? "Listening…"
                          : "Tap the microphone and ask your question"}
                    </p>
                    <p className="mt-1 text-xs leading-5 text-[#60708a]">
                      Your spoken question is transcribed in the browser, sent to Amaris Assistant, and the GPT answer is read aloud.
                    </p>
                    {voiceError ? (
                      <p role="alert" className="mt-2 text-xs leading-5 text-[#9a3412]">
                        {voiceError}
                      </p>
                    ) : null}
                  </div>
                  <p className="mt-3 text-center text-[11px] leading-4 text-[#6b7b90]">
                    Do not speak passwords, card details, OTPs, or other secrets.
                  </p>
                </div>
              )}
            </>
          )}
        </section>
      ) : null}

      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        aria-expanded={open}
        aria-controls="amaris-assistant-panel"
        className="inline-flex items-center gap-2 rounded-full bg-[#07152d] px-5 py-3.5 font-semibold text-white shadow-[0_16px_45px_rgba(7,21,45,.3)] transition hover:-translate-y-0.5 hover:bg-[#0b2a5b] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#ffcc66]"
      >
        <span className="grid size-7 place-items-center rounded-full bg-[#ffcc66] text-[#07152d]">
          <Sparkles className="size-4" aria-hidden="true" />
        </span>
        Amaris Assistant
      </button>
    </div>
  );
}
