/** Composite a transparent WebGL PNG data-URL over white background and trigger a download or return data URL. */
export function flattenPngOverWhite(rawDataUrl: string): Promise<string> {
  return new Promise((resolve, reject) => {
    const img = new window.Image();
    img.onload = () => {
      const canvas = document.createElement('canvas');
      canvas.width = img.width;
      canvas.height = img.height;
      const ctx = canvas.getContext('2d');
      if (!ctx) {
        reject(new Error('Canvas 2D context unavailable'));
        return;
      }
      ctx.fillStyle = '#ffffff';
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      ctx.drawImage(img, 0, 0);
      resolve(canvas.toDataURL('image/png'));
    };
    img.onerror = () => reject(new Error('Failed to decode canvas snapshot'));
    img.src = rawDataUrl;
  });
}

export async function downloadCanvasSnapshot(
  captureFn: (() => string | null) | null,
  filename: string,
): Promise<boolean> {
  const rawUrl = captureFn?.();
  if (!rawUrl) return false;
  const flatUrl = await flattenPngOverWhite(rawUrl);
  const link = document.createElement('a');
  link.download = filename;
  link.href = flatUrl;
  link.click();
  return true;
}
