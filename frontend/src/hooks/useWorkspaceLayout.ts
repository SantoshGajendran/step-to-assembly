import React, { useEffect, useRef, useState } from 'react';
import { loadUserPreferences, saveUserPreferences } from '../utils/preferences';

export function useWorkspaceLayout() {
  const workbenchRef = useRef<HTMLDivElement>(null);
  const [stepsPaneWidth, setStepsPaneWidth] = useState(() => {
    const width = loadUserPreferences().steps_pane_width ?? 360;
    return Math.max(280, Math.min(460, width));
  });
  const [stepsDrawerHeight, setStepsDrawerHeight] = useState(() => {
    const height = loadUserPreferences().steps_drawer_height ?? 300;
    return Math.max(260, Math.min(440, height));
  });
  const [stepsDrawerOpen, setStepsDrawerOpen] = useState(false);
  const [viewportWidth, setViewportWidth] = useState(() => window.innerWidth);
  const [resizingWorkspace, setResizingWorkspace] = useState(false);

  useEffect(() => {
    const updateViewportWidth = () => setViewportWidth(window.innerWidth);
    window.addEventListener('resize', updateViewportWidth);
    return () => window.removeEventListener('resize', updateViewportWidth);
  }, []);

  const isCompactViewport = viewportWidth < 1100;

  const resizeWorkspace = (event: React.PointerEvent<HTMLDivElement>) => {
    if (!resizingWorkspace || !workbenchRef.current) return;
    const bounds = workbenchRef.current.getBoundingClientRect();
    if (isCompactViewport) {
      setStepsDrawerHeight(Math.max(260, Math.min(440, bounds.bottom - event.clientY)));
    } else {
      setStepsPaneWidth(Math.max(280, Math.min(460, event.clientX - bounds.left)));
    }
  };

  const finishWorkspaceResize = () => {
    setResizingWorkspace(false);
    saveUserPreferences({
      steps_pane_width: stepsPaneWidth,
      steps_drawer_height: stepsDrawerHeight,
    });
  };

  const handleWorkspaceResizeKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    const amount = event.shiftKey ? 32 : 16;
    if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    if (isCompactViewport) {
      const next =
        event.key === 'Home'
          ? 260
          : event.key === 'End'
            ? 440
            : stepsDrawerHeight + (event.key === 'ArrowUp' ? amount : event.key === 'ArrowDown' ? -amount : 0);
      const height = Math.max(260, Math.min(440, next));
      setStepsDrawerHeight(height);
      saveUserPreferences({ steps_drawer_height: height });
    } else {
      const next =
        event.key === 'Home'
          ? 280
          : event.key === 'End'
            ? 460
            : stepsPaneWidth + (event.key === 'ArrowRight' ? amount : event.key === 'ArrowLeft' ? -amount : 0);
      const width = Math.max(280, Math.min(460, next));
      setStepsPaneWidth(width);
      saveUserPreferences({ steps_pane_width: width });
    }
  };

  const resetWorkspaceSize = () => {
    setStepsPaneWidth(360);
    setStepsDrawerHeight(300);
    saveUserPreferences({ steps_pane_width: 360, steps_drawer_height: 300 });
  };

  return {
    workbenchRef,
    stepsPaneWidth,
    stepsDrawerHeight,
    stepsDrawerOpen,
    setStepsDrawerOpen,
    viewportWidth,
    isCompactViewport,
    resizingWorkspace,
    setResizingWorkspace,
    resizeWorkspace,
    finishWorkspaceResize,
    resetWorkspaceSize,
    handleWorkspaceResizeKeyDown,
  };
}
