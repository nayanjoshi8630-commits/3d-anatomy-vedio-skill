import React, { useEffect, useMemo } from "react";
import { ThreeCanvas } from "@remotion/three";
import { useGLTF } from "@react-three/drei";
import { interpolate, useCurrentFrame, useVideoConfig } from "remotion";
import * as THREE from "three";

export interface AnatomyCompProps {
  glbPath: string;
  targetMeshes: string[];
  cameraPreset?: "orbit" | "anterior" | "posterior" | "three_quarter";
  backgroundColor?: string;
}

const AnatomyModel: React.FC<{
  glbPath: string;
  targetMeshes: string[];
  rotationY: number;
}> = ({ glbPath, targetMeshes, rotationY }) => {
  const { scene } = useGLTF(glbPath);

  const { neutralMat, highlightMat } = useMemo(() => {
    const neutral = new THREE.MeshStandardMaterial({
      color: new THREE.Color("#5a3232"),
      roughness: 0.65,
      metalness: 0.0,
    });
    const highlight = new THREE.MeshStandardMaterial({
      color: new THREE.Color("#dc2626"),
      emissive: new THREE.Color("#7f1d1d"),
      emissiveIntensity: 0.45,
      roughness: 0.35,
      metalness: 0.0,
    });
    return { neutralMat: neutral, highlightMat: highlight };
  }, []);

  const targetSet = useMemo(
    () => new Set(targetMeshes.map((m) => m.trim().toLowerCase())),
    [targetMeshes]
  );

  useEffect(() => {
    scene.traverse((obj) => {
      if ((obj as THREE.Mesh).isMesh) {
        const mesh = obj as THREE.Mesh;
        const low = mesh.name.trim().toLowerCase();
        const isHit =
          targetSet.has(low) ||
          Array.from(targetSet).some((t) => low.includes(t));
        mesh.material = isHit ? highlightMat : neutralMat;
      }
    });
  }, [scene, targetSet, neutralMat, highlightMat]);

  useEffect(() => {
    return () => {
      neutralMat.dispose();
      highlightMat.dispose();
    };
  }, [neutralMat, highlightMat]);

  return <primitive object={scene} rotation={[0, rotationY, 0]} />;
};

export const RemotionAnatomyComp: React.FC<AnatomyCompProps> = ({
  glbPath,
  targetMeshes,
  cameraPreset = "orbit",
  backgroundColor = "#0A0B0D",
}) => {
  const frame = useCurrentFrame();
  const { width, height, durationInFrames } = useVideoConfig();

  const rotationY = useMemo(() => {
    if (cameraPreset === "anterior") return 0;
    if (cameraPreset === "posterior") return Math.PI;
    if (cameraPreset === "three_quarter") {
      return interpolate(frame, [0, durationInFrames], [-0.6, 0.6], {
        extrapolateRight: "clamp",
      });
    }
    return interpolate(frame, [0, durationInFrames], [0, Math.PI * 2], {
      extrapolateRight: "clamp",
    });
  }, [cameraPreset, frame, durationInFrames]);

  return (
    <ThreeCanvas
      width={width}
      height={height}
      style={{ backgroundColor }}
      camera={{ fov: 42, position: [0, 0.9, 2.7], near: 0.05, far: 100 }}
    >
      <ambientLight intensity={0.45} />
      <directionalLight position={[2.2, 2.5, 2.6]} intensity={2.2} />
      <directionalLight position={[-2.4, 1.2, 1.8]} intensity={1.0} color="#dce8ff" />
      <directionalLight position={[0.2, 2.2, -2.6]} intensity={1.4} />
      <AnatomyModel
        glbPath={glbPath}
        targetMeshes={targetMeshes}
        rotationY={rotationY}
      />
    </ThreeCanvas>
  );
};
