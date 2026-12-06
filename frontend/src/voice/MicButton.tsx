import { MSG_UNAVAILABLE, type LiveVoiceState } from "./useLiveVoice";

/**
 * Mic button: one tap starts the GPT-Live conversation, the next one stops it. It reports the real state instead of
 * pretending: the icon spins while connecting, the button stays pressed while live, and it says why when it cannot.
 */
export default function MicButton({
  state,
  unavailable = false,
  onToggle,
}: {
  state: LiveVoiceState;
  /** The backend does not serve live voice: the button explains itself before the tap. */
  unavailable?: boolean;
  onToggle: () => void;
}) {
  const live = state === "live";
  const connecting = state === "connecting";
  const active = live || connecting;
  const title = unavailable ? MSG_UNAVAILABLE : active ? "Detener la conversación de voz" : "Iniciar la conversación de voz";
  return (
    <button
      type="button"
      onClick={onToggle}
      aria-label="Hablar con el copiloto"
      aria-pressed={active}
      aria-busy={connecting}
      title={title}
      className={`relative flex h-11 w-11 flex-shrink-0 select-none items-center justify-center rounded-full p-0 ${
        active ? "bg-secondary text-white" : state === "error" ? "bg-error-container text-on-error-container" : "bg-surface-container text-secondary"
      }`}
    >
      {active && <span aria-hidden="true" className="absolute inset-0 rounded-full bg-secondary/40 motion-safe:animate-ping" />}
      <span aria-hidden="true" className="material-symbols-outlined relative text-[20px]">
        {connecting ? "hourglass_top" : live ? "stop_circle" : state === "error" ? "mic_off" : "mic"}
      </span>
    </button>
  );
}
