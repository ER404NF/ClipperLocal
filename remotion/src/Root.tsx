import React from "react";
import { Composition } from "remotion";
import { Clip, ClipProps } from "./Clip";

const defaults: ClipProps = {
  fps: 30, duration: 10, src: "", srcW: 1920, srcH: 1080, layout: "blur", hook: "WAIT FOR IT", hookTop: 230, capBottom: 420,
  captions: true, chunks: [], footer: "", filler: "", facecam: { x: 0, y: 0, w: 0.25, h: 0.28 }, progress: true,
};

// One composition, 1080x1920. Python (app/remotion_engine.py) passes everything as props and the clip length as `duration`.
export const Root: React.FC = () => (
  <Composition
    id="Clip"
    component={Clip}
    width={1080}
    height={1920}
    fps={30}
    durationInFrames={300}
    defaultProps={defaults}
    calculateMetadata={({ props }) => ({
      fps: props.fps,
      durationInFrames: Math.max(1, Math.round(props.duration * props.fps)),
    })}
  />
);
