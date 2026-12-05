import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Minus, Plus, X } from "lucide-react";

function Viewer({ src, title, onClose }: { src: string; title: string; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [zoom, setZoom] = useState(1);
  useEffect(() => {
    const element = dialog.current!;
    element.showModal();
    return () => element.close();
  }, []);
  return createPortal(
    <dialog ref={dialog} className="image-viewer" aria-label={title}
      onCancel={(event) => { event.preventDefault(); onClose(); }}
      onClick={(event) => { if (event.target === dialog.current) onClose(); }}>
      <header className="image-viewer-toolbar">
        <strong>{title}</strong>
        <button className="icon-button" aria-label="缩小图片" disabled={zoom <= .5} onClick={() => setZoom(zoom - .25)}><Minus size={18} /></button>
        <button className="image-fit" onClick={() => setZoom(1)} title="适应窗口">{Math.round(zoom * 100)}%</button>
        <button className="icon-button" aria-label="放大图片" disabled={zoom >= 4} onClick={() => setZoom(zoom + .25)}><Plus size={18} /></button>
        <button className="icon-button" aria-label="关闭大图" onClick={onClose}><X size={19} /></button>
      </header>
      <div className="image-viewer-scroll" tabIndex={0} aria-label="图片，可滚动查看">
        <img src={src} alt={title} style={{ width: `${zoom * 100}%` }} />
      </div>
    </dialog>, document.body,
  );
}

export default function ImagePreview({ src, title, onError }: { src: string; title: string; onError?: () => void }) {
  const [open, setOpen] = useState(false);
  return <>
    <button className="image-preview" onClick={() => setOpen(true)} aria-label={`放大查看：${title}`}>
      <img src={src} alt={title} loading="lazy" onError={onError} />
    </button>
    {open && <Viewer src={src} title={title} onClose={() => setOpen(false)} />}
  </>;
}
