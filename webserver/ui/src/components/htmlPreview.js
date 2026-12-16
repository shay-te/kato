const VISUAL_LANGUAGES = new Set(['html', 'html-render', 'html_render', 'svg']);

export function isVisualFence(language) {
  return VISUAL_LANGUAGES.has(language.toLowerCase());
}

export function hasInlineScript(text) {
  return /<script\b|\son[a-z]+\s*=/i.test(text);
}

export function previewDocument(text, interactive) {
  const scripts = interactive ? "'unsafe-inline'" : "'none'";
  const policy = [
    "default-src 'none'", "base-uri 'none'", "form-action 'none'", "object-src 'none'",
    "style-src 'unsafe-inline'", "img-src data: blob:", "font-src data:", `script-src ${scripts}`,
  ].join('; ');
  return `<!doctype html><meta http-equiv="Content-Security-Policy" content="${policy}">
<meta name="referrer" content="no-referrer"><meta name="viewport" content="width=device-width">
<style>html{color-scheme:light dark;font:menu}body{overflow-wrap:anywhere}svg,img{max-width:100%}</style>
${text}`;
}
