import React from 'react';

/**
 * CanvasHUD - A slot-based overlay system for the 3D viewport.
 * Provides fixed positioning zones to prevent overlay collisions.
 */
export const CanvasHUD: React.FC<{
  topLeft?: React.ReactNode;
  topCenter?: React.ReactNode;
  topRight?: React.ReactNode;
  bottomLeft?: React.ReactNode;
  bottomCenter?: React.ReactNode;
  bottomRight?: React.ReactNode;
}> = ({
  topLeft,
  topCenter,
  topRight,
  bottomLeft,
  bottomCenter,
  bottomRight,
}) => (
  <div
    className="pointer-events-none absolute inset-0 z-10"
    style={{ position: 'absolute', inset: 0 }}
  >
    {topLeft && (
      <div className="pointer-events-none absolute top-3 left-3 flex flex-col gap-1.5 items-start max-w-sm">
        {topLeft}
      </div>
    )}

    {topCenter && (
      <div className="pointer-events-none absolute top-3 left-1/2 -translate-x-1/2 flex flex-col gap-1.5 items-center">
        {topCenter}
      </div>
    )}

    {topRight && (
      <div className="pointer-events-none absolute top-3 right-3 flex flex-col gap-1.5 items-end">
        {topRight}
      </div>
    )}

    {bottomLeft && (
      <div className="pointer-events-none absolute bottom-3 left-3 flex flex-col-reverse gap-1.5 items-start">
        {bottomLeft}
      </div>
    )}

    {bottomCenter && (
      <div className="pointer-events-none absolute bottom-3 left-1/2 -translate-x-1/2 flex flex-col-reverse gap-1.5 items-center">
        {bottomCenter}
      </div>
    )}

    {bottomRight && (
      <div className="pointer-events-none absolute bottom-3 right-3 flex flex-col-reverse gap-1.5 items-end">
        {bottomRight}
      </div>
    )}
  </div>
);

export const HUDSlot: React.FC<{
  children: React.ReactNode;
  className?: string;
  elevated?: boolean;
}> = ({ children, className = '', elevated = true }) => (
  <div
    className={`pointer-events-auto ${
      elevated ? 'bg-white/95 backdrop-blur border border-slate-200 shadow-lg rounded-xl p-2' : 'bg-transparent'
    } ${className}`}
    style={{ minWidth: 'min-content' }}
  >
    {children}
  </div>
);

export default CanvasHUD;
