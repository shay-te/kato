import { isImagePath, isMarkdownPath } from '../utils/markdownView.js';
import { BUBBLE_KIND } from '../constants/bubbleKind.js';
import {
  extensionOf, humanSize, looksLikeTextFile, readTextAttachment, TEXT_REJECT_REASON,
} from '../utils/textAttachment.js';

// Keep large logs readable without asking the Markdown renderer to parse megabytes.
const MAX_PREVIEW_BYTES = 2 * 1024 * 1024;
const PDF_TYPE = 'application/pdf';
const PDF_SIGNATURE = '%PDF-';

export function isAssistantReply(bubble) {
  return bubble?.props?.kind === BUBBLE_KIND.ASSISTANT;
}

export function responseDocument(turn, agent) {
  const text = turn.filter(isAssistantReply).map((bubble) => bubble.props.children).join('\n\n');
  return new File([text], `${agent} response.md`, { type: 'text/markdown' });
}

const READ_ERRORS = {
  [TEXT_REJECT_REASON.EMPTY]: 'This file is empty.',
  [TEXT_REJECT_REASON.BINARY]: 'This binary file has no text preview.',
  [TEXT_REJECT_REASON.READ_FAILED]: 'The file could not be read. Open it again to retry.',
};

export async function readBrowserDocument(file) {
  const extension = extensionOf(file.name);
  if (file.type === PDF_TYPE || extension === 'pdf') {
    const header = await readTextAttachment(file, PDF_SIGNATURE.length);
    if (header.text !== PDF_SIGNATURE) {
      return { error: 'This file could not be read as a PDF.' };
    }
    return { pdf: file.slice(0, file.size, PDF_TYPE) };
  }
  if (isImagePath(file.name) || file.type.startsWith('image/')) { return { image: file }; }
  const markdown = isMarkdownPath(file.name) || /^readme$/i.test(file.name);
  const html = extension === 'html' || extension === 'htm' || file.type === 'text/html';
  if (!markdown && !html && !looksLikeTextFile(file) && !['jsonl', 'ndjson'].includes(extension)) {
    return { error: 'No preview for this file type. Try a PDF, Markdown, HTML, text or image file.' };
  }
  const { text, truncated, reason } = await readTextAttachment(file, MAX_PREVIEW_BYTES);
  if (reason) { return { error: READ_ERRORS[reason] }; }
  if (truncated) {
    return { text, notice: `Showing the first ${humanSize(MAX_PREVIEW_BYTES)} as plain text.` };
  }
  return { text, markdown, html };
}
