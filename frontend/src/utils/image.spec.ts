import { describe, expect, it } from "vitest";

import {
  compressImageToLimit,
  fitDimensions,
  MAX_ORIGINAL_BYTES,
  nextCompressionStep,
  validateImageFile,
} from "./image";

function makeFileLike(name: string, type: string, size: number) {
  return { name, type, size };
}

describe("image utils", () => {
  it("accepts jpg/png/webp within 5MB", () => {
    expect(validateImageFile(makeFileLike("a.jpg", "image/jpeg", 1024)).ok).toBe(true);
    expect(validateImageFile(makeFileLike("a.png", "image/png", MAX_ORIGINAL_BYTES)).ok).toBe(true);
    expect(validateImageFile(makeFileLike("a.webp", "image/webp", 1024)).ok).toBe(true);
  });

  it("rejects unsupported types, empty files and files over 5MB", () => {
    expect(validateImageFile(makeFileLike("a.gif", "image/gif", 1024)).ok).toBe(false);
    expect(validateImageFile(makeFileLike("a.jpg", "image/jpeg", 0)).ok).toBe(false);
    expect(validateImageFile(makeFileLike("a.jpg", "image/jpeg", MAX_ORIGINAL_BYTES + 1)).ok).toBe(false);
  });

  it("fits dimensions while preserving aspect ratio", () => {
    expect(fitDimensions(4000, 3000, 2000)).toEqual({ width: 2000, height: 1500, scale: 0.5 });
    expect(fitDimensions(800, 600, 2000)).toEqual({ width: 800, height: 600, scale: 1 });
  });

  it("lowers quality first and then shrinks dimensions", () => {
    const base = { width: 2000, height: 1500, quality: 0.9, maxSide: 4096, maxBytes: 1024 * 1024 };
    const lowerQuality = nextCompressionStep(base, 2 * 1024 * 1024);
    expect(lowerQuality?.quality).toBe(0.8);
    expect(lowerQuality?.maxSide).toBe(4096);

    const atFloor = nextCompressionStep({ ...base, quality: 0.5 }, 2 * 1024 * 1024);
    expect(atFloor?.maxSide).toBe(Math.floor(4096 * 0.85));
    expect(atFloor?.quality).toBe(0.8);

    expect(nextCompressionStep(base, 1024)).toBeNull();
    expect(nextCompressionStep({ ...base, quality: 0.4, maxSide: 256 }, 2 * 1024 * 1024)).toBeNull();
  });

  it("returns the original file when it is already within the upload limit", async () => {
    const file = new File([new Uint8Array(1024)], "small.jpg", { type: "image/jpeg" });
    const result = await compressImageToLimit(file);
    expect(result).toBe(file);
  });

  it("rejects invalid files before compression", async () => {
    const file = new File([new Uint8Array(1024)], "bad.gif", { type: "image/gif" });
    await expect(compressImageToLimit(file)).rejects.toThrow("格式不支持");
  });
});
