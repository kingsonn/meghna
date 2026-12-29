/** Keep each /api/tts request within SpeechRequest's 400-character limit. */
export function speechChunks(text: string): string[] {
  const chunks: string[] = [];
  let rest = text.trim();
  while (rest.length > 400) {
    // Prefer a whole product line. Fall back to a word, then a Unicode-safe cut.
    const comma = rest.lastIndexOf(', ', 399);
    const space = rest.lastIndexOf(' ', 400);
    const cut = comma >= 200 ? comma + 1 : space > 0 ? space : /[\uD800-\uDBFF]/.test(rest[399]) ? 399 : 400;
    chunks.push(rest.slice(0, cut));
    rest = rest.slice(cut).trimStart();
  }
  if (rest) chunks.push(rest);
  return chunks;
}
