import type { ColorAdjustments } from "../../api/generated/types.gen";

const VERTEX_SHADER_SOURCE = `#version 300 es
precision highp float;

in vec2 a_position;
in vec2 a_texCoord;

out vec2 v_texCoord;

void main() {
  gl_Position = vec4(a_position, 0.0, 1.0);
  v_texCoord = a_texCoord;
}
`;

const FRAGMENT_SHADER_SOURCE = `#version 300 es
precision highp float;

uniform sampler2D u_image;
uniform vec2 u_resolution;

uniform float u_exposure;
uniform float u_contrast;
uniform float u_highlights;
uniform float u_shadows;
uniform float u_temperature;
uniform float u_tint;
uniform float u_saturation;
uniform float u_vibrance;
uniform float u_sharpen;
uniform float u_clarity;
uniform float u_vignette;

in vec2 v_texCoord;
out vec4 outColor;

void main() {
  vec4 texColor = texture(u_image, v_texCoord);
  if (texColor.a <= 0.0001) {
    outColor = vec4(0.0);
    return;
  }

  // Un-premultiply alpha
  vec3 rgb = texColor.rgb / texColor.a;

  // 1. Exposure
  rgb = rgb * pow(2.0, u_exposure);

  // 2. White Balance (Temperature & Tint)
  rgb.r += u_temperature * 0.15 + u_tint * 0.08;
  rgb.g -= u_tint * 0.15;
  rgb.b -= u_temperature * 0.15 - u_tint * 0.08;

  // 3. Contrast
  rgb = (rgb - 0.5) * (u_contrast + 1.0) + 0.5;

  // Luminance calculation
  float lum = dot(rgb, vec3(0.2126, 0.7152, 0.0722));

  // 4. Highlights & Shadows
  float hWeight = smoothstep(0.5, 1.0, lum);
  float sWeight = 1.0 - smoothstep(0.0, 0.5, lum);
  rgb += (u_highlights * 0.5 * hWeight) + (u_shadows * 0.5 * sWeight);

  // Recalculate lum
  lum = dot(rgb, vec3(0.2126, 0.7152, 0.0722));

  // 5. Saturation
  rgb = mix(vec3(lum), rgb, u_saturation + 1.0);

  // 6. Vibrance (boosts lower saturated pixels without blowing out skin tones)
  float maxC = max(rgb.r, max(rgb.g, rgb.b));
  float minC = min(rgb.r, min(rgb.g, rgb.b));
  float currentSat = maxC - minC;
  float vibFactor = u_vibrance * (1.0 - currentSat);
  rgb = mix(vec3(lum), rgb, 1.0 + vibFactor);

  // 7. Sharpen & 8. Clarity
  vec2 step = 1.0 / max(u_resolution, vec2(1.0));

  if (u_sharpen > 0.001) {
    vec3 center = texture(u_image, v_texCoord).rgb;
    vec3 neighborBlur = (
      texture(u_image, v_texCoord + vec2(-step.x, 0.0)).rgb +
      texture(u_image, v_texCoord + vec2(step.x, 0.0)).rgb +
      texture(u_image, v_texCoord + vec2(0.0, -step.y)).rgb +
      texture(u_image, v_texCoord + vec2(0.0, step.y)).rgb
    ) * 0.25;
    vec3 highPass = center - neighborBlur;
    rgb += highPass * (u_sharpen * 2.0);
  }

  if (abs(u_clarity) > 0.001) {
    vec3 center = texture(u_image, v_texCoord).rgb;
    vec3 wideBlur = (
      texture(u_image, v_texCoord + vec2(-2.5 * step.x, 0.0)).rgb +
      texture(u_image, v_texCoord + vec2(2.5 * step.x, 0.0)).rgb +
      texture(u_image, v_texCoord + vec2(0.0, -2.5 * step.y)).rgb +
      texture(u_image, v_texCoord + vec2(0.0, 2.5 * step.y)).rgb
    ) * 0.25;
    vec3 midPass = center - wideBlur;
    float midWeight = 1.0 - abs(lum - 0.5) * 2.0;
    rgb += midPass * (u_clarity * max(0.0, midWeight));
  }

  // 9. Vignette
  if (abs(u_vignette) > 0.001) {
    vec2 coord = (v_texCoord - 0.5) * vec2(u_resolution.x / max(u_resolution.y, 1.0), 1.0);
    float dist = length(coord);
    if (u_vignette > 0.0) {
      float vig = smoothstep(0.8, 0.35, dist * (u_vignette + 1.0));
      rgb *= vig;
    } else {
      float vig = smoothstep(0.4, 0.8, dist * (-u_vignette + 1.0));
      rgb = mix(rgb, vec3(1.0), vig * -u_vignette * 0.5);
    }
  }

  // Final Clamp & Re-premultiply alpha
  rgb = clamp(rgb, 0.0, 1.0);
  outColor = vec4(rgb * texColor.a, texColor.a);
}
`;

export const MAX_VRAM_BYTES = 256 * 1024 * 1024;
export const MAX_CACHED_TEXTURES = 16;

interface CachedTextureEntry {
  texture: WebGLTexture;
  byteSize: number;
}

export class WebGLColorPipeline {
  private canvas: HTMLCanvasElement;
  private gl: WebGL2RenderingContext | null = null;
  private program: WebGLProgram | null = null;
  private vao: WebGLVertexArrayObject | null = null;
  private vbo: WebGLBuffer | null = null;
  private isInitialized = false;
  /** Bounded LRU texture cache enforcing VRAM budget and explicit GPU cleanup. */
  private textures = new Map<TexImageSource, CachedTextureEntry>();
  private totalVramBytes = 0;
  private restoredListeners = new Set<() => void>();
  private readonly handleContextLost: (event: Event) => void;
  private readonly handleContextRestored: () => void;

  // Uniform locations
  private uResolutionLoc: WebGLUniformLocation | null = null;
  private uExposureLoc: WebGLUniformLocation | null = null;
  private uContrastLoc: WebGLUniformLocation | null = null;
  private uHighlightsLoc: WebGLUniformLocation | null = null;
  private uShadowsLoc: WebGLUniformLocation | null = null;
  private uTemperatureLoc: WebGLUniformLocation | null = null;
  private uTintLoc: WebGLUniformLocation | null = null;
  private uSaturationLoc: WebGLUniformLocation | null = null;
  private uVibranceLoc: WebGLUniformLocation | null = null;
  private uSharpenLoc: WebGLUniformLocation | null = null;
  private uClarityLoc: WebGLUniformLocation | null = null;
  private uVignetteLoc: WebGLUniformLocation | null = null;

  constructor() {
    this.canvas = document.createElement("canvas");
    this.canvas.width = 1;
    this.canvas.height = 1;
    this.handleContextLost = (event: Event) => {
      event.preventDefault();
      this.textures.clear();
      this.totalVramBytes = 0;
      this.gl = null;
      this.program = null;
      this.vao = null;
      this.vbo = null;
      this.isInitialized = false;
    };
    this.handleContextRestored = () => {
      if (this.initGL()) {
        for (const listener of this.restoredListeners) {
          listener();
        }
      }
    };
    this.canvas.addEventListener("webglcontextlost", this.handleContextLost);
    this.canvas.addEventListener("webglcontextrestored", this.handleContextRestored);
    this.initGL();
  }

  public onRestored(listener: () => void): () => void {
    this.restoredListeners.add(listener);
    return () => {
      this.restoredListeners.delete(listener);
    };
  }

  public getCachedTextureCount(): number {
    return this.textures.size;
  }

  public getTotalVramBytes(): number {
    return this.totalVramBytes;
  }

  public evictTexture(source: TexImageSource | null | undefined): void {
    if (!source) return;
    const entry = this.textures.get(source);
    if (!entry) return;
    this.textures.delete(source);
    this.totalVramBytes = Math.max(0, this.totalVramBytes - entry.byteSize);
    this.gl?.deleteTexture(entry.texture);
  }

  private evictToBudget(): void {
    const gl = this.gl;
    if (!gl) return;
    while (
      this.textures.size > 1 &&
      (this.textures.size > MAX_CACHED_TEXTURES || this.totalVramBytes > MAX_VRAM_BYTES)
    ) {
      const oldest = this.textures.entries().next().value as
        | [TexImageSource, CachedTextureEntry]
        | undefined;
      if (!oldest) break;
      const [oldestSource, oldestEntry] = oldest;
      this.textures.delete(oldestSource);
      this.totalVramBytes = Math.max(0, this.totalVramBytes - oldestEntry.byteSize);
      gl.deleteTexture(oldestEntry.texture);
    }
  }

  private initGL(): boolean {
    const gl = this.canvas.getContext("webgl2", {
      alpha: true,
      premultipliedAlpha: true,
      preserveDrawingBuffer: true,
      antialias: false,
    });

    if (!gl) {
      console.warn(
        "WebGL2 not supported on this platform. Color adjustments falling back to unaccelerated canvas.",
      );
      return false;
    }

    this.gl = gl;
    this.textures.clear();
    this.totalVramBytes = 0;

    // Compile shaders
    const vertShader = this.compileShader(gl.VERTEX_SHADER, VERTEX_SHADER_SOURCE);
    const fragShader = this.compileShader(gl.FRAGMENT_SHADER, FRAGMENT_SHADER_SOURCE);

    if (!vertShader || !fragShader) {
      if (vertShader) gl.deleteShader(vertShader);
      if (fragShader) gl.deleteShader(fragShader);
      return false;
    }

    const program = gl.createProgram();
    if (!program) {
      gl.deleteShader(vertShader);
      gl.deleteShader(fragShader);
      return false;
    }

    let linked = false;
    try {
      gl.attachShader(program, vertShader);
      gl.attachShader(program, fragShader);
      gl.linkProgram(program);
      linked = Boolean(gl.getProgramParameter(program, gl.LINK_STATUS));
      if (!linked) {
        console.error("WebGLColorPipeline link error:", gl.getProgramInfoLog(program));
        gl.deleteProgram(program);
      }
    } finally {
      gl.deleteShader(vertShader);
      gl.deleteShader(fragShader);
    }

    if (!linked) {
      return false;
    }

    this.program = program;
    gl.useProgram(program);

    // Get Uniform Locations
    this.uResolutionLoc = gl.getUniformLocation(program, "u_resolution");
    this.uExposureLoc = gl.getUniformLocation(program, "u_exposure");
    this.uContrastLoc = gl.getUniformLocation(program, "u_contrast");
    this.uHighlightsLoc = gl.getUniformLocation(program, "u_highlights");
    this.uShadowsLoc = gl.getUniformLocation(program, "u_shadows");
    this.uTemperatureLoc = gl.getUniformLocation(program, "u_temperature");
    this.uTintLoc = gl.getUniformLocation(program, "u_tint");
    this.uSaturationLoc = gl.getUniformLocation(program, "u_saturation");
    this.uVibranceLoc = gl.getUniformLocation(program, "u_vibrance");
    this.uSharpenLoc = gl.getUniformLocation(program, "u_sharpen");
    this.uClarityLoc = gl.getUniformLocation(program, "u_clarity");
    this.uVignetteLoc = gl.getUniformLocation(program, "u_vignette");

    // Full screen quad buffer
    const quadVertices = new Float32Array([
      // pos: x, y,  tex: u, v
      -1, -1, 0, 1, 1, -1, 1, 1, -1, 1, 0, 0, -1, 1, 0, 0, 1, -1, 1, 1, 1, 1, 1, 0,
    ]);

    const vao = gl.createVertexArray();
    gl.bindVertexArray(vao);
    this.vao = vao;

    const vbo = gl.createBuffer();
    this.vbo = vbo;
    gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
    gl.bufferData(gl.ARRAY_BUFFER, quadVertices, gl.STATIC_DRAW);

    const aPosLoc = gl.getAttribLocation(program, "a_position");
    const aTexLoc = gl.getAttribLocation(program, "a_texCoord");

    gl.enableVertexAttribArray(aPosLoc);
    gl.vertexAttribPointer(aPosLoc, 2, gl.FLOAT, false, 4 * 4, 0);

    gl.enableVertexAttribArray(aTexLoc);
    gl.vertexAttribPointer(aTexLoc, 2, gl.FLOAT, false, 4 * 4, 2 * 4);

    this.isInitialized = true;
    return true;
  }

  private compileShader(type: number, source: string): WebGLShader | null {
    if (!this.gl) return null;
    const shader = this.gl.createShader(type);
    if (!shader) return null;

    this.gl.shaderSource(shader, source);
    this.gl.compileShader(shader);

    if (!this.gl.getShaderParameter(shader, this.gl.COMPILE_STATUS)) {
      console.error("WebGLColorPipeline shader compile error:", this.gl.getShaderInfoLog(shader));
      this.gl.deleteShader(shader);
      return null;
    }
    return shader;
  }

  public getCanvas(): HTMLCanvasElement {
    return this.canvas;
  }

  public render(
    sourceImage: TexImageSource,
    adjustments: ColorAdjustments = {},
    width?: number,
    height?: number,
  ): HTMLCanvasElement {
    const gl = this.gl;
    if (!gl || !this.isInitialized || !this.program) {
      return this.canvas;
    }

    const imgWidth =
      width ||
      (sourceImage as HTMLImageElement).naturalWidth ||
      (sourceImage as HTMLCanvasElement).width ||
      1;
    const imgHeight =
      height ||
      (sourceImage as HTMLImageElement).naturalHeight ||
      (sourceImage as HTMLCanvasElement).height ||
      1;

    if (this.canvas.width !== imgWidth || this.canvas.height !== imgHeight) {
      this.canvas.width = imgWidth;
      this.canvas.height = imgHeight;
    }

    gl.viewport(0, 0, imgWidth, imgHeight);
    gl.useProgram(this.program);
    gl.bindVertexArray(this.vao);

    // Upload the source only when this exact source has not been seen before.
    // Adjustment changes reuse the uploaded texture and promote it to MRU.
    gl.activeTexture(gl.TEXTURE0);
    const cached = this.textures.get(sourceImage);
    if (!cached) {
      const created = gl.createTexture();
      if (!created) return this.canvas;
      gl.bindTexture(gl.TEXTURE_2D, created);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, sourceImage);
      const byteSize = Math.max(1, imgWidth) * Math.max(1, imgHeight) * 4;
      this.textures.set(sourceImage, { texture: created, byteSize });
      this.totalVramBytes += byteSize;
      this.evictToBudget();
    } else {
      // Promote to most-recently-used position
      this.textures.delete(sourceImage);
      this.textures.set(sourceImage, cached);
      gl.bindTexture(gl.TEXTURE_2D, cached.texture);
    }

    // Upload uniforms
    gl.uniform2f(this.uResolutionLoc, imgWidth, imgHeight);
    gl.uniform1f(this.uExposureLoc, adjustments.exposure ?? 0.0);
    gl.uniform1f(this.uContrastLoc, adjustments.contrast ?? 0.0);
    gl.uniform1f(this.uHighlightsLoc, adjustments.highlights ?? 0.0);
    gl.uniform1f(this.uShadowsLoc, adjustments.shadows ?? 0.0);
    gl.uniform1f(this.uTemperatureLoc, adjustments.temperature ?? 0.0);
    gl.uniform1f(this.uTintLoc, adjustments.tint ?? 0.0);
    gl.uniform1f(this.uSaturationLoc, adjustments.saturation ?? 0.0);
    gl.uniform1f(this.uVibranceLoc, adjustments.vibrance ?? 0.0);
    gl.uniform1f(this.uSharpenLoc, adjustments.sharpen ?? 0.0);
    gl.uniform1f(this.uClarityLoc, adjustments.clarity ?? 0.0);
    gl.uniform1f(this.uVignetteLoc, adjustments.vignette ?? 0.0);

    // Draw full screen quad
    gl.drawArrays(gl.TRIANGLES, 0, 6);

    return this.canvas;
  }

  /**
   * Render one layer into its own 2D canvas, which Konva consumes directly.
   *
   * A single WebGL context processes one layer at a time and the result is
   * copied into the caller's stable per-layer canvas, so live contexts stay
   * independent of the raster layer count.
   *
   * Args:
   *   destination: Stable per-layer output canvas.
   *   sourceImage: Layer source image or canvas.
   *   adjustments: Eleven color adjustments.
   *   width: Optional output width; defaults to the source size.
   *   height: Optional output height; defaults to the source size.
   *
   * Returns:
   *   The destination canvas containing the rendered layer.
   */
  public renderInto(
    destination: HTMLCanvasElement,
    sourceImage: TexImageSource,
    adjustments: ColorAdjustments = {},
    width?: number,
    height?: number,
  ): HTMLCanvasElement {
    if (!this.gl || !this.isInitialized) {
      // Without WebGL2 the layer still renders from its raw source.
      const imgWidth =
        width ||
        (sourceImage as HTMLImageElement).naturalWidth ||
        (sourceImage as HTMLCanvasElement).width ||
        1;
      const imgHeight =
        height ||
        (sourceImage as HTMLImageElement).naturalHeight ||
        (sourceImage as HTMLCanvasElement).height ||
        1;
      if (destination.width !== imgWidth || destination.height !== imgHeight) {
        destination.width = imgWidth;
        destination.height = imgHeight;
      }
      const context = destination.getContext("2d");
      if (context) {
        context.clearRect(0, 0, imgWidth, imgHeight);
        context.drawImage(sourceImage as unknown as CanvasImageSource, 0, 0, imgWidth, imgHeight);
      }
      return destination;
    }

    const rendered = this.render(sourceImage, adjustments, width, height);
    if (destination.width !== rendered.width || destination.height !== rendered.height) {
      destination.width = rendered.width;
      destination.height = rendered.height;
    }
    const context = destination.getContext("2d");
    if (context) {
      context.clearRect(0, 0, destination.width, destination.height);
      context.drawImage(rendered, 0, 0);
    }
    return destination;
  }

  public destroy(): void {
    this.canvas.removeEventListener("webglcontextlost", this.handleContextLost);
    this.canvas.removeEventListener("webglcontextrestored", this.handleContextRestored);
    this.restoredListeners.clear();
    if (this.gl) {
      for (const entry of this.textures.values()) {
        this.gl.deleteTexture(entry.texture);
      }
      this.textures.clear();
      this.totalVramBytes = 0;
      if (this.vao) this.gl.deleteVertexArray?.(this.vao);
      if (this.vbo) this.gl.deleteBuffer?.(this.vbo);
      if (this.program) this.gl.deleteProgram(this.program);
      this.vao = null;
      this.vbo = null;
      this.program = null;
      this.isInitialized = false;
      this.gl = null;
    }
    this.canvas.width = 0;
    this.canvas.height = 0;
  }
}

let sharedPipeline: WebGLColorPipeline | null = null;

/**
 * Return the editor-wide WebGL pipeline.
 *
 * All raster layers share one WebGL2 context; each layer keeps its own 2D
 * output canvas and source textures are cached by source identity.
 */
export function getSharedColorPipeline(): WebGLColorPipeline {
  if (!sharedPipeline) {
    sharedPipeline = new WebGLColorPipeline();
  }
  return sharedPipeline;
}
