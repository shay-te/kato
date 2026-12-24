import { useState } from 'react';
import { chatImageUrl, fileRawUrl } from '../api.js';
import { countNoun } from '../utils/pluralize.js';
import ImagePreviewModal from './ImagePreviewModal.jsx';

// The images of a "You asked" prompt, as small thumbnails under its text; a
// click opens one at full size. It used to say only "(2 images attached)".
// ``images`` are drawable refs (utils/promptImages.js): bytes here, or a
// transcript record to fetch by — loaded only once the thumbnail is drawn.
export default function PromptImages({ images, taskId = '' }) {
  const [openIndex, setOpenIndex] = useState(null);
  const sources = (images || []).map((ref) => {
    if (ref.path) { return fileRawUrl(taskId, ref.path); }
    return ref.src || chatImageUrl(taskId, ref.record, ref.index);
  });
  if (sources.length === 0) { return null; }
  const openSource = openIndex == null ? '' : sources[openIndex] || '';
  return (
    <div className="chat-prompt-images" aria-label={countNoun(sources.length, 'image')}>
      {sources.map((src, index) => (
        <button
          key={index}
          type="button"
          className="chat-prompt-image"
          onClick={() => setOpenIndex(index)}
          aria-label={`Open image ${index + 1} larger`}
          data-tooltip="Click to see it larger"
        >
          <img src={src} alt="" loading="lazy" />
        </button>
      ))}
      {openSource && (
        <ImagePreviewModal
          src={openSource}
          title={sources.length > 1 ? `Image ${openIndex + 1} of ${sources.length}` : 'Image'}
          onClose={() => setOpenIndex(null)}
        />
      )}
    </div>
  );
}
