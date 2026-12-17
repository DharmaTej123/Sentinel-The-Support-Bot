interface ReasonChip {
  label: string;
  tone: "amber" | "red" | "teal";
}

function decodeReason(raw: string): ReasonChip {
  if (raw.startsWith("category=")) {
    const category = raw.split("=")[1];
    return { label: `${capitalize(category)} category`, tone: "amber" };
  }
  if (raw.startsWith("hard_guardrail:")) {
    return { label: "Guardrail: refund commitment blocked", tone: "red" };
  }
  if (raw.startsWith("low_confidence=")) {
    const value = parseFloat(raw.split("=")[1]);
    return { label: `Low confidence (${Math.round(value * 100)}%)`, tone: "amber" };
  }
  if (raw === "no_relevant_kb_content_found") {
    return { label: "No matching KB content", tone: "amber" };
  }
  if (raw === "weak_kb_match") {
    return { label: "Weak KB match", tone: "amber" };
  }
  if (raw === "critic_did_not_pass_after_max_revisions") {
    return { label: "Critic never passed the draft", tone: "red" };
  }
  return { label: raw, tone: "teal" };
}

function capitalize(s: string) {
  return s.charAt(0).toUpperCase() + s.slice(1);
}

const TONE_CLASSES: Record<ReasonChip["tone"], string> = {
  amber: "bg-[#e8a33d]/12 text-[#e8a33d] border-[#e8a33d]/30",
  red: "bg-[#e0654d]/12 text-[#e0654d] border-[#e0654d]/30",
  teal: "bg-[#4fd1c5]/12 text-[#4fd1c5] border-[#4fd1c5]/30",
};

export function EscalationReasonChips({ reason }: { reason: string }) {
  const tokens = reason
    .split(";")
    .map((t) => t.trim())
    .filter(Boolean);

  if (tokens.length === 0) return null;

  return (
    <div className="flex flex-wrap gap-1.5">
      {tokens.map((token, i) => {
        const chip = decodeReason(token);
        return (
          <span
            key={i}
            className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-[11px] font-medium font-mono tracking-tight ${TONE_CLASSES[chip.tone]}`}
          >
            {chip.label}
          </span>
        );
      })}
    </div>
  );
}
