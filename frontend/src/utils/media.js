// Resolves a stored image reference into a browser-loadable URL.
// Uploaded images are stored as relative paths (e.g. "/uploads/abc.png");
// legacy external URLs and data URIs are returned unchanged.

const rawBase = import.meta.env.VITE_API_BASE_URL || '';
const API_ORIGIN = rawBase.replace(/\/+$/, '');

export const resolveAssetUrl = (url) => {
  if (!url || typeof url !== 'string') return '';

  const trimmed = url.trim();

  if (!trimmed) return '';

  if (
    /^(https?:)?\/\//i.test(trimmed) ||
    trimmed.startsWith('data:') ||
    trimmed.startsWith('blob:')
  ) {
    return trimmed;
  }

  if (trimmed.startsWith('/')) {
    return `${API_ORIGIN}${trimmed}`;
  }

  return `${API_ORIGIN}/${trimmed}`;
};

export const IMAGE_ACCEPT = 'image/png,image/jpeg,image/webp,image/gif';
export const IMAGE_MAX_BYTES = 3 * 1024 * 1024;
