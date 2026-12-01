"use client";

import type { ChatMessage } from "@/lib/types";
import type { SpeechPlayback } from "@/hooks/use-read-aloud";
import { PauseIcon, PlayIcon, SpeakerIcon } from "@/components/icons";

export function ReadAloudButton({
  message,
  playback,
  onToggle,
}: {
  message: ChatMessage;
  playback: SpeechPlayback;
  onToggle: (message: ChatMessage) => void;
}) {
  const isCurrent = playback.messageId === message.id;
  const label = isCurrent ? (playback.paused ? "Resume" : "Pause") : "Read aloud";
  const accessibleLabel = isCurrent
    ? (playback.paused ? "Resume reading this answer" : "Pause reading this answer")
    : "Read this answer aloud";

  return (
    <button
      className={`read-aloud-button${isCurrent ? " read-aloud-button--active" : ""}`}
      type="button"
      aria-label={accessibleLabel}
      aria-pressed={isCurrent && !playback.paused}
      onClick={() => onToggle(message)}
    >
      {isCurrent ? (playback.paused ? <PlayIcon /> : <PauseIcon />) : <SpeakerIcon />}
      <span>{label}</span>
    </button>
  );
}
