// Provider/logo mapping for agent avatars. Offline-safe: we render a colored badge
// with the provider's initial (no external logo fetch), so it always renders.

const PROVIDER_LETTER: Record<string, string> = {
  anthropic: "C",   // Claude
  openai: "O",
  deepseek: "D",
  google: "G",
  meta: "L",        // Llama
  mistral: "M",
  xai: "X",
  qwen: "Q",
  generic: "•",
};

const PROVIDER_NAME: Record<string, string> = {
  anthropic: "Anthropic",
  openai: "OpenAI",
  deepseek: "DeepSeek",
  google: "Google",
  meta: "Meta",
  mistral: "Mistral",
  xai: "xAI",
  qwen: "Qwen",
  generic: "Model",
};

export function avatarLetter(avatar?: string | null): string {
  return (avatar && PROVIDER_LETTER[avatar]) || "•";
}

export function providerName(avatar?: string | null): string {
  return (avatar && PROVIDER_NAME[avatar]) || "Model";
}

export function Avatar({
  color,
  avatar,
  size = 26,
  title,
}: {
  color: string;
  avatar?: string | null;
  size?: number;
  title?: string;
}) {
  return (
    <span
      className="avatar"
      title={title}
      style={{
        background: color,
        width: size,
        height: size,
        fontSize: size * 0.5,
        lineHeight: `${size}px`,
      }}
    >
      {avatarLetter(avatar)}
    </span>
  );
}
