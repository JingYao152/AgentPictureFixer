import { afterEach, describe, expect, it, vi } from "vitest";
import type { ColorAdjustments } from "../../../api/generated/types.gen";
import {
  MAX_CACHED_TEXTURES,
  MAX_VRAM_BYTES,
  WebGLColorPipeline,
  getSharedColorPipeline,
} from "../WebGLColorPipeline";

interface FakeGL {
  gl: WebGL2RenderingContext;
  texImage2D: ReturnType<typeof vi.fn>;
  deleteTexture: ReturnType<typeof vi.fn>;
  deleteShader: ReturnType<typeof vi.fn>;
  deleteBuffer: ReturnType<typeof vi.fn>;
  deleteVertexArray: ReturnType<typeof vi.fn>;
  deleteProgram: ReturnType<typeof vi.fn>;
  webglContexts: () => number;
}

function installFakeWebGL(): FakeGL {
  const texImage2D = vi.fn();
  const deleteTexture = vi.fn();
  const deleteShader = vi.fn();
  const deleteBuffer = vi.fn();
  const deleteVertexArray = vi.fn();
  const deleteProgram = vi.fn();
  const gl = {
    VERTEX_SHADER: 1,
    FRAGMENT_SHADER: 2,
    COMPILE_STATUS: 3,
    LINK_STATUS: 4,
    ARRAY_BUFFER: 5,
    STATIC_DRAW: 6,
    FLOAT: 7,
    TEXTURE_2D: 8,
    TEXTURE_WRAP_S: 9,
    TEXTURE_WRAP_T: 10,
    CLAMP_TO_EDGE: 11,
    TEXTURE_MIN_FILTER: 12,
    TEXTURE_MAG_FILTER: 13,
    LINEAR: 14,
    TEXTURE0: 15,
    RGBA: 16,
    UNSIGNED_BYTE: 17,
    TRIANGLES: 18,
    createShader: vi.fn(() => ({})),
    shaderSource: vi.fn(),
    compileShader: vi.fn(),
    getShaderParameter: vi.fn(() => true),
    getShaderInfoLog: vi.fn(() => ""),
    deleteShader,
    createProgram: vi.fn(() => ({})),
    attachShader: vi.fn(),
    linkProgram: vi.fn(),
    getProgramParameter: vi.fn(() => true),
    getProgramInfoLog: vi.fn(() => ""),
    useProgram: vi.fn(),
    getUniformLocation: vi.fn(() => ({})),
    createVertexArray: vi.fn(() => ({})),
    bindVertexArray: vi.fn(),
    createBuffer: vi.fn(() => ({})),
    bindBuffer: vi.fn(),
    bufferData: vi.fn(),
    getAttribLocation: vi.fn(() => 0),
    enableVertexAttribArray: vi.fn(),
    vertexAttribPointer: vi.fn(),
    createTexture: vi.fn(() => ({})),
    bindTexture: vi.fn(),
    texParameteri: vi.fn(),
    texImage2D,
    viewport: vi.fn(),
    activeTexture: vi.fn(),
    uniform2f: vi.fn(),
    uniform1f: vi.fn(),
    drawArrays: vi.fn(),
    deleteProgram,
    deleteTexture,
    deleteBuffer,
    deleteVertexArray,
  };

  let webglContexts = 0;
  const spy = vi.spyOn(HTMLCanvasElement.prototype, "getContext");
  spy.mockImplementation(((type: string) => {
    if (type === "webgl2") {
      webglContexts += 1;
      return gl;
    }
    return null;
  }) as typeof HTMLCanvasElement.prototype.getContext);

  return {
    gl: gl as unknown as WebGL2RenderingContext,
    texImage2D,
    deleteTexture,
    deleteShader,
    deleteBuffer,
    deleteVertexArray,
    deleteProgram,
    webglContexts: () => webglContexts,
  };
}

function makeSource(width: number, height: number): HTMLCanvasElement {
  const source = document.createElement("canvas");
  source.width = width;
  source.height = height;
  return source;
}

describe("WebGLColorPipeline", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("creates an offscreen canvas element", () => {
    const pipeline = new WebGLColorPipeline();
    const canvas = pipeline.getCanvas();
    expect(canvas).toBeDefined();
    expect(canvas.nodeName).toBe("CANVAS");
  });

  it("handles empty or default adjustments without throwing", () => {
    const pipeline = new WebGLColorPipeline();
    const canvas = pipeline.getCanvas();
    const dummySource = makeSource(100, 100);

    const adjustments: ColorAdjustments = {
      exposure: 0.25,
      contrast: -0.1,
      highlights: 0.15,
      shadows: -0.05,
      temperature: 0.2,
      tint: -0.1,
      saturation: 0.3,
      vibrance: 0.1,
      sharpen: 0.4,
      clarity: 0.2,
      vignette: 0.5,
    };

    expect(() => {
      pipeline.render(dummySource, adjustments, 100, 100);
    }).not.toThrow();

    expect(canvas).toBeDefined();
    pipeline.destroy();
  });

  it("uploads a 12MP source texture once across a simulated slider drag", () => {
    const fake = installFakeWebGL();
    const pipeline = new WebGLColorPipeline();
    const source = makeSource(4000, 3000);

    pipeline.render(source, { exposure: 0 }, 4000, 3000);
    for (let frame = 1; frame <= 30; frame += 1) {
      pipeline.render(source, { exposure: frame / 100 }, 4000, 3000);
    }

    expect(fake.texImage2D).toHaveBeenCalledTimes(1);
  });

  it("renders 20 raster layers through one shared context", () => {
    const fake = installFakeWebGL();
    const pipeline = getSharedColorPipeline();
    const sources = Array.from({ length: 20 }, () => makeSource(64, 64));
    const destinations = Array.from({ length: 20 }, () => document.createElement("canvas"));

    destinations.forEach((destination, index) => {
      pipeline.renderInto(destination, sources[index], { exposure: 0.1 }, 64, 64);
    });

    expect(getSharedColorPipeline()).toBe(pipeline);
    expect(fake.webglContexts()).toBeLessThanOrEqual(8);
    for (const destination of destinations) {
      expect(destination.width).toBe(64);
      expect(destination.height).toBe(64);
    }
  });

  it("evicts LRU textures via gl.deleteTexture when exceeding texture count cap (16)", () => {
    const fake = installFakeWebGL();
    const pipeline = new WebGLColorPipeline();
    const sources = Array.from({ length: MAX_CACHED_TEXTURES + 4 }, () => makeSource(64, 64));

    for (const source of sources) {
      pipeline.render(source, {}, 64, 64);
    }

    expect(pipeline.getCachedTextureCount()).toBe(MAX_CACHED_TEXTURES);
    expect(fake.deleteTexture).toHaveBeenCalledTimes(4);
    pipeline.destroy();
  });

  it("evicts LRU textures via gl.deleteTexture when exceeding 256MB VRAM budget", () => {
    const fake = installFakeWebGL();
    const pipeline = new WebGLColorPipeline();
    // 4096 x 4096 x 4 = 64MB per texture -> 5 textures = 320MB > 256MB -> 1 evicted (4 kept = 256MB)
    const sources = Array.from({ length: 5 }, () => makeSource(4096, 4096));

    for (const source of sources) {
      pipeline.render(source, {}, 4096, 4096);
    }

    expect(pipeline.getTotalVramBytes()).toBeLessThanOrEqual(MAX_VRAM_BYTES);
    expect(pipeline.getCachedTextureCount()).toBe(4);
    expect(fake.deleteTexture).toHaveBeenCalledTimes(1);

    // Explicit evictTexture removes remaining entry and deletes GPU texture
    pipeline.evictTexture(sources[4]);
    expect(pipeline.getCachedTextureCount()).toBe(3);
    expect(fake.deleteTexture).toHaveBeenCalledTimes(2);
    pipeline.destroy();
  });

  it("deletes compiled shaders after linking and cleans up VAO/VBO/program/textures on destroy", () => {
    const fake = installFakeWebGL();
    const pipeline = new WebGLColorPipeline();
    expect(fake.deleteShader).toHaveBeenCalledTimes(2);

    const source = makeSource(128, 128);
    pipeline.render(source, {}, 128, 128);
    pipeline.destroy();

    expect(fake.deleteTexture).toHaveBeenCalledTimes(1);
    expect(fake.deleteVertexArray).toHaveBeenCalledTimes(1);
    expect(fake.deleteBuffer).toHaveBeenCalledTimes(1);
    expect(fake.deleteProgram).toHaveBeenCalledTimes(1);
    expect(pipeline.getCanvas().width).toBe(0);
    expect(pipeline.getCanvas().height).toBe(0);
  });

  it("notifies onRestored listeners after webglcontextlost and webglcontextrestored", () => {
    installFakeWebGL();
    const pipeline = new WebGLColorPipeline();
    const listener = vi.fn();
    const unsubscribe = pipeline.onRestored(listener);

    const canvas = pipeline.getCanvas();
    const lostEvent = new Event("webglcontextlost", { cancelable: true });
    canvas.dispatchEvent(lostEvent);
    expect(lostEvent.defaultPrevented).toBe(true);

    canvas.dispatchEvent(new Event("webglcontextrestored"));
    expect(listener).toHaveBeenCalledTimes(1);

    unsubscribe();
    canvas.dispatchEvent(new Event("webglcontextrestored"));
    expect(listener).toHaveBeenCalledTimes(1);
    pipeline.destroy();
  });
});
