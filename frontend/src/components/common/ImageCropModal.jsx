import React, { useState, useEffect, useRef, useCallback } from 'react';
import { Modal } from './Modal';
import { ZoomIn, ZoomOut, RotateCcw, Check, Crop, AlertCircle } from 'lucide-react';

/**
 * Reusable interactive image cropper modal (drag-to-reposition + zoom + live preview).
 * Exports a cropped File via HTML5 Canvas before upload.
 */
export const ImageCropModal = ({
  file,
  imageSrc = null,
  isOpen,
  onCancel,
  onCropComplete,
  aspectRatio = 1,
  cropShape = 'rect',
  title = 'Crop Image'
}) => {
  const [imageUrl, setImageUrl] = useState('');
  const [naturalSize, setNaturalSize] = useState({ width: 0, height: 0 });
  const [zoom, setZoom] = useState(1);
  const [offset, setOffset] = useState({ x: 0, y: 0 });
  const [isDragging, setIsDragging] = useState(false);
  const [isApplying, setIsApplying] = useState(false);
  const [imageError, setImageError] = useState('');
  // Remote images are first requested with CORS so the canvas stays readable
  // for cropping; if the host forbids it we retry without CORS (preview only).
  const [corsMode, setCorsMode] = useState('anonymous');

  const isRemoteSource = !file && !!imageSrc;

  const dragStartRef = useRef({ x: 0, y: 0, startOffsetX: 0, startOffsetY: 0 });
  const imgRef = useRef(null);
  const previewCanvasRef = useRef(null);

  const VIEWPORT_WIDTH = 280;
  const VIEWPORT_HEIGHT = Math.round(VIEWPORT_WIDTH / aspectRatio);

  // Load the selected local file (object URL) or an online image URL
  useEffect(() => {
    if (!isOpen || (!file && !imageSrc)) {
      setImageUrl('');
      setImageError('');
      return;
    }

    setZoom(1);
    setOffset({ x: 0, y: 0 });
    setNaturalSize({ width: 0, height: 0 });
    setImageError('');

    if (file) {
      const url = URL.createObjectURL(file);
      setImageUrl(url);

      return () => {
        URL.revokeObjectURL(url);
      };
    }

    setCorsMode('anonymous');
    setImageUrl(imageSrc);
  }, [file, imageSrc, isOpen]);

  // Base scale so the image covers the crop viewport at zoom = 1
  const getBaseScale = useCallback(() => {
    if (!naturalSize.width || !naturalSize.height) return 1;
    return Math.max(
      VIEWPORT_WIDTH / naturalSize.width,
      VIEWPORT_HEIGHT / naturalSize.height
    );
  }, [naturalSize, VIEWPORT_WIDTH, VIEWPORT_HEIGHT]);

  // Clamp pan offset so the crop box stays covered by the image
  const clampOffset = useCallback(
    (nextX, nextY, nextZoom) => {
      if (!naturalSize.width || !naturalSize.height) return { x: 0, y: 0 };
      const scale = getBaseScale() * nextZoom;
      const renderedW = naturalSize.width * scale;
      const renderedH = naturalSize.height * scale;
      const maxOffsetX = Math.max(0, (renderedW - VIEWPORT_WIDTH) / 2);
      const maxOffsetY = Math.max(0, (renderedH - VIEWPORT_HEIGHT) / 2);

      return {
        x: Math.min(maxOffsetX, Math.max(-maxOffsetX, nextX)),
        y: Math.min(maxOffsetY, Math.max(-maxOffsetY, nextY))
      };
    },
    [naturalSize, getBaseScale, VIEWPORT_WIDTH, VIEWPORT_HEIGHT]
  );

  useEffect(() => {
    setOffset((prev) => clampOffset(prev.x, prev.y, zoom));
  }, [zoom, clampOffset]);

  // Render live cropped preview thumbnail
  useEffect(() => {
    const canvas = previewCanvasRef.current;
    const img = imgRef.current;
    if (!canvas || !img || !naturalSize.width || !naturalSize.height) return;

    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const scale = getBaseScale() * zoom;
    const renderedW = naturalSize.width * scale;
    const renderedH = naturalSize.height * scale;
    const imgLeft = (VIEWPORT_WIDTH - renderedW) / 2 + offset.x;
    const imgTop = (VIEWPORT_HEIGHT - renderedH) / 2 + offset.y;

    const sx = Math.max(0, -imgLeft / scale);
    const sy = Math.max(0, -imgTop / scale);
    const sw = Math.min(naturalSize.width - sx, VIEWPORT_WIDTH / scale);
    const sh = Math.min(naturalSize.height - sy, VIEWPORT_HEIGHT / scale);

    canvas.width = 120;
    canvas.height = Math.round(120 / aspectRatio);
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(img, sx, sy, sw, sh, 0, 0, canvas.width, canvas.height);
  }, [naturalSize, zoom, offset, getBaseScale, VIEWPORT_WIDTH, VIEWPORT_HEIGHT, aspectRatio]);

  const handlePointerDown = (e) => {
    e.preventDefault();
    setIsDragging(true);
    dragStartRef.current = {
      x: e.clientX,
      y: e.clientY,
      startOffsetX: offset.x,
      startOffsetY: offset.y
    };
  };

  useEffect(() => {
    if (!isDragging) return;

    const handlePointerMove = (e) => {
      const dx = e.clientX - dragStartRef.current.x;
      const dy = e.clientY - dragStartRef.current.y;
      setOffset(
        clampOffset(
          dragStartRef.current.startOffsetX + dx,
          dragStartRef.current.startOffsetY + dy,
          zoom
        )
      );
    };

    const handlePointerUp = () => setIsDragging(false);

    window.addEventListener('pointermove', handlePointerMove);
    window.addEventListener('pointerup', handlePointerUp);
    return () => {
      window.removeEventListener('pointermove', handlePointerMove);
      window.removeEventListener('pointerup', handlePointerUp);
    };
  }, [isDragging, clampOffset, zoom]);

  const handleApply = async () => {
    const img = imgRef.current;
    if (!img || !naturalSize.width || !naturalSize.height) return;

    setIsApplying(true);
    setImageError('');
    try {
      const scale = getBaseScale() * zoom;
      const renderedW = naturalSize.width * scale;
      const renderedH = naturalSize.height * scale;
      const imgLeft = (VIEWPORT_WIDTH - renderedW) / 2 + offset.x;
      const imgTop = (VIEWPORT_HEIGHT - renderedH) / 2 + offset.y;

      const sx = Math.max(0, -imgLeft / scale);
      const sy = Math.max(0, -imgTop / scale);
      const sw = Math.min(naturalSize.width - sx, VIEWPORT_WIDTH / scale);
      const sh = Math.min(naturalSize.height - sy, VIEWPORT_HEIGHT / scale);

      const outputWidth = 800;
      const outputHeight = Math.round(outputWidth / aspectRatio);
      const canvas = document.createElement('canvas');
      canvas.width = outputWidth;
      canvas.height = outputHeight;

      const ctx = canvas.getContext('2d');
      ctx.drawImage(img, sx, sy, sw, sh, 0, 0, outputWidth, outputHeight);

      const mimeType =
        file?.type === 'image/png' || file?.type === 'image/webp'
          ? file.type
          : 'image/jpeg';

      let blob;
      try {
        blob = await new Promise((resolve) =>
          canvas.toBlob(resolve, mimeType, 0.92)
        );
      } catch (canvasError) {
        // A SecurityError means the canvas was tainted by a cross-origin image
        // that the host did not serve with permissive CORS headers.
        if (canvasError?.name === 'SecurityError') {
          throw new Error(
            'This image is hosted on a site that does not allow cropping. Please upload the file instead or use a different image URL.'
          );
        }
        throw canvasError;
      }

      if (!blob) {
        throw new Error(
          isRemoteSource
            ? 'This image could not be cropped because its host does not allow direct access. Please upload the file instead or use a different image URL.'
            : 'Could not process the cropped image. Please try again.'
        );
      }

      const ext =
        mimeType === 'image/png'
          ? '.png'
          : mimeType === 'image/webp'
            ? '.webp'
            : '.jpg';
      const baseName = (file?.name || 'image').replace(/\.[^.]+$/, '');
      const croppedFile = new File([blob], `${baseName}${ext}`, {
        type: mimeType
      });

      await onCropComplete(croppedFile);
    } catch (err) {
      setImageError(err?.message || 'Could not process the cropped image.');
    } finally {
      setIsApplying(false);
    }
  };

  const scale = getBaseScale() * zoom;

  return (
    <Modal
      isOpen={isOpen}
      onClose={onCancel}
      title={title}
      subtitle="Drag to reposition and use the slider to zoom before saving"
      maxWidth="max-w-md"
    >
      <div className="space-y-4">
        {/* Interactive Crop Area */}
        <div className="flex flex-col items-center gap-3">
          <div
            onPointerDown={handlePointerDown}
            style={{ width: VIEWPORT_WIDTH, height: VIEWPORT_HEIGHT }}
            className={`relative overflow-hidden bg-slate-900 border-2 border-blue-500/70 select-none touch-none ${
              isDragging ? 'cursor-grabbing' : 'cursor-grab'
            } ${cropShape === 'circle' ? 'rounded-full' : 'rounded-2xl'}`}
          >
            {imageUrl && (
              <img
                key={`${imageUrl}|${corsMode || 'plain'}`}
                ref={imgRef}
                src={imageUrl}
                crossOrigin={isRemoteSource && corsMode ? corsMode : undefined}
                alt="Crop preview"
                draggable={false}
                onLoad={(e) => {
                  setImageError('');
                  setNaturalSize({
                    width: e.currentTarget.naturalWidth,
                    height: e.currentTarget.naturalHeight
                  });
                }}
                onError={() => {
                  // Retry without CORS so the preview can still render; the
                  // crop step reports clearly if the canvas becomes tainted.
                  if (isRemoteSource && corsMode) {
                    setCorsMode(null);
                    return;
                  }

                  setNaturalSize({ width: 0, height: 0 });
                  setImageError(
                    isRemoteSource
                      ? 'Could not load this image URL. Make sure the link points directly to a JPG, PNG, WEBP or GIF file.'
                      : 'Could not load the selected image. Please try another file.'
                  );
                }}
                style={{
                  position: 'absolute',
                  left: '50%',
                  top: '50%',
                  width: naturalSize.width ? `${naturalSize.width * scale}px` : 'auto',
                  height: naturalSize.height ? `${naturalSize.height * scale}px` : 'auto',
                  maxWidth: 'none',
                  transform: `translate(calc(-50% + ${offset.x}px), calc(-50% + ${offset.y}px))`
                }}
              />
            )}
            {/* Subtle Rule-of-Thirds Overlay */}
            <div className="pointer-events-none absolute inset-0 border border-white/30" />
          </div>

          {/* Zoom Controls */}
          <div className="w-full flex items-center gap-2 px-2">
            <button
              type="button"
              onClick={() => setZoom((z) => Math.max(1, Number((z - 0.2).toFixed(2))))}
              className="p-1.5 rounded-lg bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300 hover:bg-slate-200"
              aria-label="Zoom out"
            >
              <ZoomOut className="w-3.5 h-3.5" />
            </button>
            <input
              type="range"
              min="1"
              max="3"
              step="0.05"
              value={zoom}
              onChange={(e) => setZoom(Number(e.target.value))}
              aria-label="Zoom level"
              className="flex-1 accent-blue-600"
            />
            <button
              type="button"
              onClick={() => setZoom((z) => Math.min(3, Number((z + 0.2).toFixed(2))))}
              className="p-1.5 rounded-lg bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300 hover:bg-slate-200"
              aria-label="Zoom in"
            >
              <ZoomIn className="w-3.5 h-3.5" />
            </button>
            <button
              type="button"
              onClick={() => {
                setZoom(1);
                setOffset({ x: 0, y: 0 });
              }}
              className="p-1.5 rounded-lg bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300 hover:bg-slate-200"
              title="Reset crop"
              aria-label="Reset crop"
            >
              <RotateCcw className="w-3.5 h-3.5" />
            </button>
          </div>

          {/* Live Result Preview */}
          <div className="flex items-center gap-3 p-2.5 rounded-xl bg-slate-50 dark:bg-slate-800/60 w-full">
            <canvas
              ref={previewCanvasRef}
              className={`w-12 h-12 shrink-0 bg-slate-200 dark:bg-slate-700 object-cover border border-slate-200 dark:border-slate-700 ${
                cropShape === 'circle' ? 'rounded-full' : 'rounded-xl'
              }`}
            />
            <div className="text-[11px] text-slate-500 dark:text-slate-400">
              <div className="font-bold text-slate-700 dark:text-slate-200 flex items-center gap-1">
                <Crop className="w-3 h-3 text-blue-600" />
                Final Cropped Preview
              </div>
              <div>Zoom: {zoom.toFixed(1)}x • Saved cleanly before upload</div>
            </div>
          </div>
        </div>

        {imageError && (
          <div className="flex items-start gap-2 p-2.5 rounded-xl bg-rose-50 dark:bg-rose-950/40 border border-rose-200 dark:border-rose-900 text-[11px] font-medium text-rose-700 dark:text-rose-300">
            <AlertCircle className="w-3.5 h-3.5 shrink-0 mt-0.5" />
            <span>{imageError}</span>
          </div>
        )}

        {/* Footer Actions */}
        <div className="flex items-center justify-end gap-2 pt-3 border-t border-slate-100 dark:border-slate-800">
          <button
            type="button"
            onClick={onCancel}
            disabled={isApplying}
            className="px-4 py-2 text-xs font-medium text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800 rounded-xl transition-colors"
          >
            Cancel
          </button>
          <button
            type="button"
            onClick={handleApply}
            disabled={isApplying || !naturalSize.width || !!imageError}
            className="flex items-center gap-1.5 px-4 py-2 text-xs font-bold text-white bg-blue-600 hover:bg-blue-700 disabled:opacity-50 rounded-xl shadow-sm transition-colors"
          >
            <Check className="w-3.5 h-3.5" />
            {isApplying ? 'Applying...' : 'Save & Upload'}
          </button>
        </div>
      </div>
    </Modal>
  );
};
