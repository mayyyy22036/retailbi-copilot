export type InlinePart = { kind: "text" | "strong" | "code"; text: string };

const INLINE_RE = /(\*\*[^*\n]+\*\*|`[^`\n]+`)/g;

/**
 * Markdown minimal des réponses du LLM : **gras** et `code`. Pas de HTML injecté : React échappe le texte.
 * Un ** encore ouvert pendant le streaming reste affiché tel quel jusqu'à sa fermeture.
 */
export function parseInline(text: string): InlinePart[] {
  const parts: InlinePart[] = [];
  let last = 0;
  for (const m of text.matchAll(INLINE_RE)) {
    const start = m.index ?? 0;
    if (start > last) parts.push({ kind: "text", text: text.slice(last, start) });
    const token = m[0];
    parts.push(token.startsWith("**") ? { kind: "strong", text: token.slice(2, -2) } : { kind: "code", text: token.slice(1, -1) });
    last = start + token.length;
  }
  if (last < text.length) parts.push({ kind: "text", text: text.slice(last) });
  return parts;
}
