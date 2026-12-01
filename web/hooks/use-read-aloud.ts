"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { ChatMessage } from "@/lib/types";
import { speechTextForMessage } from "@/lib/speech";

export type SpeechPlayback = {
  messageId: string | null;
  paused: boolean;
};

export function useReadAloud() {
  const [supported, setSupported] = useState(false);
  const [playback, setPlayback] = useState<SpeechPlayback>({ messageId: null, paused: false });
  const utteranceRef = useRef<SpeechSynthesisUtterance | null>(null);

  const stop = useCallback(() => {
    if (typeof window !== "undefined" && "speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
    utteranceRef.current = null;
    setPlayback({ messageId: null, paused: false });
  }, []);

  useEffect(() => {
    const available = "speechSynthesis" in window && "SpeechSynthesisUtterance" in window;
    setSupported(available);
    return stop;
  }, [stop]);

  const toggle = useCallback((message: ChatMessage) => {
    if (!("speechSynthesis" in window) || !("SpeechSynthesisUtterance" in window)) return;

    if (playback.messageId === message.id) {
      if (playback.paused) {
        window.speechSynthesis.resume();
        setPlayback({ messageId: message.id, paused: false });
      } else {
        window.speechSynthesis.pause();
        setPlayback({ messageId: message.id, paused: true });
      }
      return;
    }

    utteranceRef.current = null;
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(speechTextForMessage(message));
    utterance.lang = document.documentElement.lang || navigator.language || "en-IN";
    utterance.rate = 0.95;
    utterance.onend = () => {
      if (utteranceRef.current === utterance) {
        utteranceRef.current = null;
        setPlayback({ messageId: null, paused: false });
      }
    };
    utterance.onerror = utterance.onend;
    utteranceRef.current = utterance;
    setPlayback({ messageId: message.id, paused: false });
    window.speechSynthesis.speak(utterance);
  }, [playback]);

  return { supported, playback, stop, toggle };
}
