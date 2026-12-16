import React, { useEffect, useRef, useState } from 'react';
import { AlertTriangle, Eye, X } from 'lucide-react';
import type { AssemblyStep, ProjectSettings } from '../types';

export interface LiveSheetPreviewProps {
  fileHash: string;
  glbFiles: Record<string, string>;
  sequenceSource: 'automatic' | 'recorded';
  steps: AssemblyStep[];
  recordedSteps: AssemblyStep[];
  settings: ProjectSettings;
  activeStepNumber: number | null;
  activeSubassemblyId: string | null;
  onLoadingChange?: (detail: string | null) => void;
  onFocusPartNo?: (partNo: string) => void;
  onClose: () => void;
}

export const LiveSheetPreview: React.FC<LiveSheetPreviewProps> = ({
  fileHash,
  glbFiles,
  sequenceSource,
  steps,
  recordedSteps,
  settings,
  activeStepNumber,
  activeSubassemblyId,
  onLoadingChange,
  onFocusPartNo,
  onClose,
}) => {
  const iframeRef = useRef<HTMLIFrameElement | null>(null);
  const preloadedHashRef = useRef<string | null>(null);
  const [iframeReady, setIframeReady] = useState(false);
  const [preloaded, setPreloaded] = useState(false);
  const [rendering, setRendering] = useState(false);
  const [sheetMeta, setSheetMeta] = useState<{
    sheetNum: number;
    totalSheets: number;
    title: string;
  } | null>(null);
  const [occludedParts, setOccludedParts] = useState<string[]>([]);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const renderSeqRef = useRef(0);

  useEffect(() => {
    onLoadingChange?.(
      rendering ? 'Updating preview' : !preloaded ? 'Loading 3D renderer' : null
    );
    return () => onLoadingChange?.(null);
  }, [onLoadingChange, preloaded, rendering]);

  useEffect(() => {
    const onMessage = (ev: MessageEvent) => {
      if (ev.source !== iframeRef.current?.contentWindow) return;
      const msg = ev.data;
      if (!msg || typeof msg !== 'object') return;
      if (msg.type === 'preview-ready') {
        setIframeReady(true);
      } else if (msg.type === 'preview-preloaded') {
        preloadedHashRef.current = fileHash;
        setPreloaded(true);
      } else if (msg.type === 'sheet-rendered') {
        setRendering(false);
        setOccludedParts(Array.isArray(msg.occludedParts) ? msg.occludedParts : []);
      }
    };
    window.addEventListener('message', onMessage);
    return () => window.removeEventListener('message', onMessage);
  }, [fileHash]);

  useEffect(() => {
    if (!iframeReady) return;
    if (preloadedHashRef.current === fileHash) {
      setPreloaded(true);
      return;
    }
    setPreloaded(false);
    iframeRef.current?.contentWindow?.postMessage(
      { type: 'preload', glbFiles },
      '*'
    );
  }, [iframeReady, fileHash, glbFiles]);

  useEffect(() => {
    if (!preloaded) return;
    const mySeq = ++renderSeqRef.current;
    const ctrl = new AbortController();
    setErrorMsg(null);
    const timer = window.setTimeout(async () => {
      setRendering(true);
      try {
        const res = await fetch(`/api/export/${fileHash}/sheet-spec`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          signal: ctrl.signal,
          body: JSON.stringify({
            sequence_source: sequenceSource,
            step_number: activeStepNumber,
            subassembly_id: activeSubassemblyId,
            steps,
            recorded_sequence: recordedSteps.length > 0 ? { steps: recordedSteps } : null,
            clear_recorded_sequence: recordedSteps.length === 0,
            settings,
          }),
        });
        if (renderSeqRef.current !== mySeq || ctrl.signal.aborted) return;
        if (!res.ok) {
          setRendering(false);
          setErrorMsg(`Preview failed (HTTP ${res.status}).`);
          return;
        }
        const data = await res.json();
        if (renderSeqRef.current !== mySeq || ctrl.signal.aborted) return;
        if (!data.spec) {
          setRendering(false);
          setErrorMsg('No matching sheet for current selection.');
          return;
        }
        setSheetMeta({
          sheetNum: Number(data.spec.sheet_num ?? 1),
          totalSheets: Number(data.total_sheets ?? data.spec.total_sheets ?? 1),
          title: String(data.spec.title ?? 'Sheet Preview'),
        });
        iframeRef.current?.contentWindow?.postMessage(
          { type: 'render', spec: data.spec },
          '*'
        );
      } catch (err) {
        if (ctrl.signal.aborted || renderSeqRef.current !== mySeq) return;
        setRendering(false);
        setErrorMsg(err instanceof Error ? err.message : 'Preview request failed.');
      }
    }, 180);

    return () => {
      window.clearTimeout(timer);
      ctrl.abort();
    };
  }, [
    preloaded,
    fileHash,
    sequenceSource,
    activeStepNumber,
    activeSubassemblyId,
    steps,
    recordedSteps,
    settings,
  ]);

  return (
    <div
      data-testid="live-sheet-preview"
      className="w-[46%] min-w-[340px] max-w-[660px] bg-slate-100 border-l border-slate-300 flex flex-col shrink-0"
    >
      <div className="px-3 py-2 bg-white border-b border-slate-200 flex items-center justify-between gap-2 text-xs">
        <div className="flex items-center gap-2 min-w-0">
          <Eye size={14} className="text-[#3F7CCB] shrink-0" />
          <span className="font-bold text-[#0B2A4A] truncate">
            {sheetMeta
              ? `Sheet ${sheetMeta.sheetNum}/${sheetMeta.totalSheets}: ${sheetMeta.title}`
              : 'Live Sheet Preview'}
          </span>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="p-1 rounded hover:bg-slate-100 text-slate-500 hover:text-slate-800"
          title="Close Live Sheet Preview"
          aria-label="Close Live Sheet Preview"
        >
          <X size={14} />
        </button>
      </div>

      <div className="flex-1 p-3 flex items-center justify-center overflow-hidden min-h-0">
        <div className="w-full max-h-full aspect-[1.414/1] bg-white rounded-md shadow-md border border-slate-300 overflow-hidden relative">
          <iframe
            ref={iframeRef}
            title="Live PDF Sheet Preview"
            src="/sheet-renderer/sheet_renderer.html?preview=1"
            className="w-full h-full border-0 bg-white"
          />
        </div>
      </div>

      {errorMsg && (
        <div className="px-3 py-1.5 bg-red-50 border-t border-red-200 text-[11px] text-red-800">
          {errorMsg}
        </div>
      )}

      {occludedParts.length > 0 && (
        <div className="px-3 py-2 bg-amber-50 border-t border-amber-300 text-[11px] text-amber-950 flex items-center justify-between gap-2 flex-wrap">
          <div className="flex items-center gap-1.5 flex-wrap">
            <AlertTriangle size={13} className="text-amber-600 shrink-0" />
            <span>
              Hidden callout(s) in current camera:{' '}
              {occludedParts.map((partNo, idx) => (
                <React.Fragment key={partNo}>
                  {idx > 0 ? ', ' : ''}
                  <button
                    type="button"
                    onClick={() => onFocusPartNo?.(partNo)}
                    className="font-bold underline hover:text-[#3F7CCB]"
                  >
                    {partNo}
                  </button>
                </React.Fragment>
              ))}
            </span>
          </div>
          <span className="text-[10px] text-amber-800 font-medium">
            Orbit 3D view &amp; click <strong>Cam</strong> in Inspector
          </span>
        </div>
      )}
    </div>
  );
};
