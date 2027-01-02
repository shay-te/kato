import { useEscapeKey } from '../hooks/useEscapeKey.js';
import ModalShell from './ModalShell.jsx';

// One image at full size: the composer's attachment thumbnails and the chat's
// prompt thumbnails both open it. Escape, the ×, or a click outside closes it.
export default function ImagePreviewModal({ src, title = 'Image preview', onClose }) {
  useEscapeKey(onClose, true);
  return (
    <ModalShell ariaLabel="Image preview" title={title} extraClass="image-preview-modal" onClose={onClose}>
      <img className="image-preview-full" src={src} alt={title} />
    </ModalShell>
  );
}
