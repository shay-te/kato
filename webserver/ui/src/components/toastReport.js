const GLYPHS = { success: '✓', error: '✗', warning: '⚠', skipped: '•' };

export function toastGlyph(kind) {
  return GLYPHS[kind] || 'ℹ';
}

export function repoRow(kind, entry, detail) {
  return { kind, repository: String(entry.repository_id), detail: String(detail) };
}

// Keep plain text for the report's non-visual consumers. Only structured rows get styled.
export function repoReport(lines) {
  const message = lines.map((line) => {
    if (typeof line === 'string') { return line; }
    return `${toastGlyph(line.kind)} ${line.repository}: ${line.detail}`;
  }).join('\n');
  if (lines.every((line) => typeof line === 'string')) { return { message }; }
  return { message, repoRows: lines };
}
