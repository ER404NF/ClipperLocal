import React from "react";
import { AbsoluteFill, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { Video } from "@remotion/media";

export type Word = { start: number; end: number; text: string };
export type Chunk = { start: number; end: number; words: Word[] };
export type ClipProps = {
  fps: number; duration: number;
  src: string; srcW: number; srcH: number;          // the trimmed source clip (relative to the public folder) and its size
  layout: "blur" | "facecam" | "split" | "crop" | "bubble";
  hook: string; hookTop: number;                     // hook text and its distance from the top (px), clear of each app's buttons
  captions: boolean; chunks: Chunk[]; capBottom: number;
  footer: string; filler: string;
  facecam: { x: number; y: number; w: number; h: number };   // facecam position as fractions of the source frame
  progress: boolean;
};

const W = 1080, H = 1920;
const FONT = "Arial, Helvetica, sans-serif";

// A window onto part of the source video: shows the rectangle (x, y, w, h) (fractions of the frame) filling a box.
const Region: React.FC<{ src: string; srcW: number; srcH: number; r: { x: number; y: number; w: number; h: number }; boxW: number; boxH: number; muted?: boolean }> =
  ({ src, srcW, srcH, r, boxW, boxH, muted = true }) => {
    const scale = Math.max(boxW / (r.w * srcW), boxH / (r.h * srcH));
    const vw = srcW * scale, vh = srcH * scale;
    const left = -(r.x * srcW * scale) - ((r.w * srcW * scale - boxW) / 2);
    const top = -(r.y * srcH * scale) - ((r.h * srcH * scale - boxH) / 2);
    return (
      <div style={{ width: boxW, height: boxH, overflow: "hidden", position: "relative" }}>
        <Video src={staticFile(src)} muted={muted} objectFit="fill" style={{ position: "absolute", left, top, width: vw, height: vh }} />
      </div>
    );
  };

const Cover: React.FC<{ src: string; w: number; h: number; muted?: boolean; style?: React.CSSProperties }> = ({ src, w, h, muted = true, style }) => (
  <Video src={staticFile(src)} muted={muted} objectFit="cover" style={{ width: w, height: h, ...style }} />
);

const Background: React.FC<ClipProps> = (p) => {
  const full = { x: 0, y: 0, w: 1, h: 1 };
  if (p.layout === "facecam") {
    return (
      <AbsoluteFill>
        <Region src={p.src} srcW={p.srcW} srcH={p.srcH} r={p.facecam} boxW={W} boxH={640} />
        <div style={{ position: "absolute", top: 640 }}><Cover src={p.src} w={W} h={1280} muted={false} /></div>
      </AbsoluteFill>
    );
  }
  if (p.layout === "split") {
    return (
      <AbsoluteFill>
        <Cover src={p.src} w={W} h={960} muted={false} />
        <div style={{ position: "absolute", top: 960, width: W, height: 960, overflow: "hidden" }}>
          {p.filler ? <Video src={staticFile(p.filler)} muted loop objectFit="cover" style={{ width: W, height: 960 }} /> : null}
        </div>
      </AbsoluteFill>
    );
  }
  if (p.layout === "crop") return <AbsoluteFill><Cover src={p.src} w={W} h={H} muted={false} /></AbsoluteFill>;
  if (p.layout === "bubble") {
    return (
      <AbsoluteFill>
        <Cover src={p.src} w={W} h={H} muted={false} />
        <div style={{ position: "absolute", right: 40, top: 150, width: 352, height: 352, borderRadius: 24, border: "6px solid white", overflow: "hidden" }}>
          <Region src={p.src} srcW={p.srcW} srcH={p.srcH} r={p.facecam} boxW={340} boxH={340} />
        </div>
      </AbsoluteFill>
    );
  }
  // blur: the whole frame sharp in the middle, a blurred, darker copy filling the background
  return (
    <AbsoluteFill>
      <Cover src={p.src} w={W} h={H} style={{ filter: "blur(28px) brightness(0.88)", transform: "scale(1.1)" }} />
      <AbsoluteFill style={{ justifyContent: "center", alignItems: "center" }}>
        <Video src={staticFile(p.src)} objectFit="contain" style={{ width: W, height: H }} />
      </AbsoluteFill>
    </AbsoluteFill>
  );
};

const Hook: React.FC<{ text: string; top: number }> = ({ text, top }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const pop = spring({ frame, fps, config: { damping: 12, stiffness: 160 } });
  const out = interpolate(frame, [fps * 3.8, fps * 4.5], [1, 0], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  if (!text || frame > fps * 4.5) return null;
  return (
    <div style={{ position: "absolute", top, left: 60, right: 60, display: "flex", justifyContent: "center", opacity: out, transform: `scale(${0.7 + 0.3 * pop})` }}>
      <div style={{ background: "white", color: "black", fontFamily: FONT, fontWeight: 900, fontSize: 64, lineHeight: 1.1, padding: "18px 30px", borderRadius: 16, textAlign: "center", textTransform: "uppercase" }}>{text}</div>
    </div>
  );
};

const Captions: React.FC<{ chunks: Chunk[]; bottom: number }> = ({ chunks, bottom }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const t = frame / fps;
  const chunk = chunks.find((c) => t >= c.start && t < c.end);
  if (!chunk) return null;
  const pop = spring({ frame: frame - Math.round(chunk.start * fps), fps, config: { damping: 14, stiffness: 220 } });
  // shrink long chunks so three words always fit inside the frame (uppercase Arial is about 0.76em per letter)
  const chars = chunk.words.map((w) => w.text).join(" ").length;
  const size = Math.max(48, Math.min(88, Math.floor((W - 160) / (Math.max(chars, 1) * 0.76))));
  return (
    <div style={{ position: "absolute", left: 60, right: 60, bottom, display: "flex", justifyContent: "center", transform: `scale(${0.85 + 0.15 * pop})` }}>
      <div style={{ fontFamily: FONT, fontWeight: 900, fontSize: size, maxWidth: W - 120, textAlign: "center", textTransform: "uppercase", lineHeight: 1.05, WebkitTextStroke: "8px black", paintOrder: "stroke fill" }}>
        {chunk.words.map((w, i) => (
          <span key={i} style={{ color: t >= w.start && t < w.end ? "#FFE500" : "white", marginRight: 18 }}>{w.text}</span>
        ))}
      </div>
    </div>
  );
};

export const Clip: React.FC<ClipProps> = (p) => {
  const frame = useCurrentFrame();
  const total = Math.max(1, Math.round(p.duration * p.fps));
  return (
    <AbsoluteFill style={{ backgroundColor: "black" }}>
      <Background {...p} />
      <Hook text={p.hook} top={p.hookTop} />
      {p.captions ? <Captions chunks={p.chunks} bottom={p.capBottom} /> : null}
      {p.footer ? <div style={{ position: "absolute", bottom: 70, width: W, textAlign: "center", fontFamily: FONT, fontSize: 34, color: "rgba(255,255,255,0.75)" }}>{p.footer}</div> : null}
      {p.progress ? <div style={{ position: "absolute", bottom: 0, left: 0, height: 8, width: (W * frame) / total, background: "#FFE500" }} /> : null}
    </AbsoluteFill>
  );
};
