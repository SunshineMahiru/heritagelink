export const ACCEPTED_IMAGE_TYPES = ["image/jpeg", "image/png", "image/webp"] as const;

export const MAX_ORIGINAL_BYTES = 5 * 1024 * 1024;
export const MAX_UPLOAD_BYTES = 1024 * 1024;
export const MAX_IMAGES = 9;
/** 服务端要求像素宽高均在 256～8192 之间。 */
export const MIN_IMAGE_SIDE = 256;
export const MAX_IMAGE_SIDE = 8192;

export interface ImageValidationResult {
  ok: boolean;
  error?: string;
}

export function validateImageFile(file: Pick<File, "type" | "size" | "name">): ImageValidationResult {
  if (!(ACCEPTED_IMAGE_TYPES as readonly string[]).includes(file.type)) {
    return { ok: false, error: `「${file.name}」格式不支持，仅支持 jpg / png / webp。` };
  }
  if (file.size <= 0) {
    return { ok: false, error: `「${file.name}」文件为空。` };
  }
  if (file.size > MAX_ORIGINAL_BYTES) {
    return { ok: false, error: `「${file.name}」超过 5MB，请更换图片。` };
  }
  return { ok: true };
}

export function fitDimensions(
  width: number,
  height: number,
  maxSide: number,
): { width: number; height: number; scale: number } {
  const longest = Math.max(width, height);
  if (longest <= maxSide || longest <= 0) {
    return { width, height, scale: 1 };
  }
  const scale = maxSide / longest;
  return {
    width: Math.max(1, Math.round(width * scale)),
    height: Math.max(1, Math.round(height * scale)),
    scale,
  };
}

export interface CompressionPlanInput {
  width: number;
  height: number;
  quality: number;
  maxSide: number;
  maxBytes: number;
}

/**
 * 根据上一轮压缩结果决定下一轮参数：先降质量，质量已低则缩边。
 * 返回 null 表示已无法继续压缩。
 */
export function nextCompressionStep(current: CompressionPlanInput, producedBytes: number): CompressionPlanInput | null {
  if (producedBytes <= current.maxBytes) {
    return null;
  }
  if (current.quality > 0.5) {
    return { ...current, quality: Math.max(0.4, Number((current.quality - 0.1).toFixed(2))) };
  }
  const nextSide = Math.floor(current.maxSide * 0.85);
  if (nextSide < MIN_IMAGE_SIDE) {
    return null;
  }
  return { ...current, maxSide: nextSide, quality: 0.8 };
}

export interface LoadedImage {
  width: number;
  height: number;
  source: CanvasImageSource;
  cleanup: () => void;
}

async function loadImage(file: File): Promise<LoadedImage> {
  const url = URL.createObjectURL(file);
  try {
    const image = new Image();
    image.decoding = "async";
    await new Promise<void>((resolve, reject) => {
      image.onload = () => resolve();
      image.onerror = () => reject(new Error("图片解码失败，请更换图片。"));
      image.src = url;
    });
    return {
      width: image.naturalWidth || image.width,
      height: image.naturalHeight || image.height,
      source: image,
      cleanup: () => URL.revokeObjectURL(url),
    };
  } catch (error) {
    URL.revokeObjectURL(url);
    throw error;
  }
}

function canvasToBlob(canvas: HTMLCanvasElement, type: string, quality: number): Promise<Blob> {
  return new Promise((resolve, reject) => {
    canvas.toBlob(
      (blob) => {
        if (blob) {
          resolve(blob);
        } else {
          reject(new Error("图片压缩失败，请重试。"));
        }
      },
      type,
      quality,
    );
  });
}

export interface CompressImageOptions {
  maxBytes?: number;
  maxSide?: number;
  mimeType?: string;
}

/**
 * 前端图片压缩：原始 ≤5MB 的图片压缩至 ≤1MB。
 * 多轮降低质量并必要时缩小尺寸；若最终仍无法满足限制则抛出错误。
 */
export async function compressImageToLimit(file: File, options: CompressImageOptions = {}): Promise<File> {
  const validation = validateImageFile(file);
  if (!validation.ok) {
    throw new Error(validation.error ?? "图片不合法");
  }
  const maxBytes = options.maxBytes ?? MAX_UPLOAD_BYTES;
  if (file.size <= maxBytes) {
    return file;
  }

  const mimeType = options.mimeType ?? (file.type === "image/webp" ? "image/webp" : "image/jpeg");
  const loaded = await loadImage(file);
  try {
    if (loaded.width < MIN_IMAGE_SIDE || loaded.height < MIN_IMAGE_SIDE) {
      throw new Error(`图片像素宽高需不小于 ${MIN_IMAGE_SIDE}px。`);
    }
    let plan: CompressionPlanInput = {
      width: loaded.width,
      height: loaded.height,
      quality: 0.9,
      maxSide: Math.min(options.maxSide ?? MAX_IMAGE_SIDE, MAX_IMAGE_SIDE),
      maxBytes,
    };

    for (let attempt = 0; attempt < 10; attempt += 1) {
      const fitted = fitDimensions(loaded.width, loaded.height, plan.maxSide);
      const canvas = document.createElement("canvas");
      canvas.width = fitted.width;
      canvas.height = fitted.height;
      const context = canvas.getContext("2d");
      if (!context) {
        throw new Error("当前浏览器不支持图片压缩。");
      }
      context.drawImage(loaded.source, 0, 0, fitted.width, fitted.height);
      const blob = await canvasToBlob(canvas, mimeType, plan.quality);
      if (blob.size <= maxBytes) {
        const extension = mimeType === "image/webp" ? "webp" : "jpg";
        const baseName = file.name.replace(/\.[^.]+$/, "");
        return new File([blob], `${baseName}.${extension}`, { type: mimeType, lastModified: Date.now() });
      }
      const next = nextCompressionStep(plan, blob.size);
      if (!next) {
        break;
      }
      plan = { ...plan, ...next };
    }
    throw new Error("图片压缩后仍超过 1MB，请更换分辨率更低的图片。");
  } finally {
    loaded.cleanup();
  }
}
