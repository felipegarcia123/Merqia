"use client";

import { useEffect, useRef, useState, type ChangeEvent } from "react";
import { Camera, Check, CircleAlert, Flashlight, ImagePlus, Keyboard, RotateCw, ScanLine, X, ZoomIn } from "lucide-react";
import type { BrowserMultiFormatOneDReader } from "@zxing/browser";
import type { DecodeHintType as DecodeHint } from "@zxing/library";
import { api } from "@/lib/api";
import { observeCode, recentlyAdded, sourceRegion, type StableRead } from "./scannerCore";

type Props = {
  onScan: (barcode: string) => Promise<boolean>;
  onManual: (barcode: string) => void;
  onClose: () => void;
};
type CueKind = "starting" | "searching" | "closer" | "light" | "detected" | "adding" | "added" | "not-found" | "error";
type Cue = { kind: CueKind; text: string };
type CameraCapabilities = MediaTrackCapabilities & { torch?: boolean; zoom?: { min: number; max: number; step?: number } };
type CameraSettings = MediaTrackSettings & { zoom?: number };

async function readerForStore(): Promise<BrowserMultiFormatOneDReader> {
  const [{ BrowserMultiFormatOneDReader }, { BarcodeFormat, DecodeHintType }] = await Promise.all([
    import("@zxing/browser"), import("@zxing/library"),
  ]);
  const hints = new Map<DecodeHint, unknown>([
    [DecodeHintType.POSSIBLE_FORMATS, [BarcodeFormat.EAN_13, BarcodeFormat.EAN_8, BarcodeFormat.UPC_A, BarcodeFormat.CODE_128]],
    [DecodeHintType.TRY_HARDER, true],
  ]);
  return new BrowserMultiFormatOneDReader(hints);
}

function cameraError(error: unknown): string {
  const name = error instanceof Error ? error.name : "";
  if (name === "NotAllowedError" || name === "PermissionDeniedError")
    return "Permite la cámara en Safari o elige una foto.";
  if (name === "NotFoundError" || name === "DevicesNotFoundError")
    return "No se encontró una cámara. Usa una foto o el código manual.";
  return "No se pudo abrir la cámara. Puedes usar una foto o escribir el código.";
}

async function catalogCode(scanned: string): Promise<string | null> {
  const candidates = [scanned];
  if (/^0\d{12}$/.test(scanned)) candidates.push(scanned.slice(1));
  else if (/^\d{12}$/.test(scanned)) candidates.push(`0${scanned}`);
  for (const code of candidates) {
    const matches = await api.search(code);
    if (matches.some(product => product.barcode === code)) return code;
  }
  return null;
}

function decodePhoto(reader: BrowserMultiFormatOneDReader, image: HTMLImageElement): string {
  const canvas = document.createElement("canvas");
  const scale = Math.min(1, 2000 / Math.max(image.naturalWidth, image.naturalHeight));
  canvas.width = Math.max(1, Math.round(image.naturalWidth * scale));
  canvas.height = Math.max(1, Math.round(image.naturalHeight * scale));
  const context = canvas.getContext("2d", { willReadFrequently: true });
  if (!context) throw new Error("Canvas unavailable");
  context.drawImage(image, 0, 0, canvas.width, canvas.height);
  try { return reader.decodeFromCanvas(canvas).getText(); } catch { /* Try a contrast boost for low-light photos. */ }
  if ("filter" in context) {
    context.filter = "contrast(1.55) brightness(1.08)";
    context.drawImage(image, 0, 0, canvas.width, canvas.height);
    try { return reader.decodeFromCanvas(canvas).getText(); } catch { /* No barcode in this variant. */ }
  }
  throw new Error("Barcode not found");
}

export function CameraBarcodeScanner({ onScan, onManual, onClose }: Props) {
  const video = useRef<HTMLVideoElement>(null);
  const viewport = useRef<HTMLDivElement>(null);
  const guide = useRef<HTMLDivElement>(null);
  const stream = useRef<MediaStream | null>(null);
  const reader = useRef<BrowserMultiFormatOneDReader | null>(null);
  const frameTimer = useRef<number | null>(null);
  const confirmTimer = useRef<number | null>(null);
  const cameraAllowed = useRef(true);
  const inFlight = useRef(false);
  const confirming = useRef(false);
  const lastRead = useRef({ code: "", at: 0 });
  const onScanRef = useRef(onScan);
  const onCloseRef = useRef(onClose);
  onScanRef.current = onScan;
  onCloseRef.current = onClose;

  const [attempt, setAttempt] = useState(0);
  const [cue, setCue] = useState<Cue>({ kind: "starting", text: "Preparando cámara" });
  const [unknownCode, setUnknownCode] = useState("");
  const [torchAvailable, setTorchAvailable] = useState(false);
  const [torchOn, setTorchOn] = useState(false);
  const [zoomRange, setZoomRange] = useState<{ min: number; max: number } | null>(null);
  const [zoom, setZoom] = useState(1);

  function show(kind: CueKind, text: string) {
    setCue(current => current.kind === kind && current.text === text ? current : { kind, text });
  }

  function stopCamera() {
    if (frameTimer.current !== null) window.clearTimeout(frameTimer.current);
    frameTimer.current = null;
    stream.current?.getTracks().forEach(track => track.stop());
    stream.current = null;
    if (video.current) video.current.srcObject = null;
    setTorchOn(false);
  }

  async function accept(code: string) {
    const barcode = code.trim();
    const now = Date.now();
    if (!barcode || inFlight.current || recentlyAdded(lastRead.current, barcode, now)) return;
    inFlight.current = true;
    cameraAllowed.current = false;
    lastRead.current = { code: barcode, at: now };
    stopCamera();
    setUnknownCode("");
    show("adding", "Agregando producto");
    try {
      const matchedCode = await catalogCode(barcode);
      if (!matchedCode) {
        setUnknownCode(barcode);
        show("not-found", "Código no encontrado");
        return;
      }
      if (await onScanRef.current(matchedCode)) {
        show("added", "Producto agregado");
        confirmTimer.current = window.setTimeout(() => onCloseRef.current(), 620);
      } else {
        setUnknownCode(barcode);
        show("error", "No se pudo agregar. Inténtalo de nuevo.");
      }
    } catch {
      setUnknownCode(barcode);
      show("error", "Sin conexión con el catálogo. Reintenta o escribe el código.");
    } finally {
      inFlight.current = false;
    }
  }

  useEffect(() => {
    let cancelled = false;
    cameraAllowed.current = true;
    confirming.current = false;
    inFlight.current = false;
    setUnknownCode("");
    setTorchAvailable(false);
    setZoomRange(null);
    if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
      show("error", window.isSecureContext
        ? "La cámara no está disponible aquí. Usa foto o código manual."
        : "La cámara requiere HTTPS. Usa foto o código manual.");
      return;
    }
    show("starting", "Preparando cámara");
    void (async () => {
      const instance = reader.current ?? await readerForStore();
      if (cancelled) return;
      reader.current = instance;
      const constraints: MediaStreamConstraints = { audio: false, video: {
        facingMode: { exact: "environment" }, width: { ideal: 1920 }, height: { ideal: 1080 }, frameRate: { ideal: 30 },
      } };
      let media: MediaStream;
      try { media = await navigator.mediaDevices.getUserMedia(constraints); }
      catch (error) {
        if (error instanceof Error && (error.name === "OverconstrainedError" || error.name === "NotFoundError"))
          media = await navigator.mediaDevices.getUserMedia({ audio: false, video: { facingMode: { ideal: "environment" } } });
        else throw error;
      }
      if (cancelled || !cameraAllowed.current) { media.getTracks().forEach(track => track.stop()); return; }
      stream.current = media;
      const element = video.current;
      if (!element) return;
      element.srcObject = media;
      await element.play();
      if (!element.videoWidth || !element.videoHeight) {
        await new Promise<void>((resolve, reject) => {
          const timeout = window.setTimeout(() => reject(new Error("Camera metadata timed out")), 6000);
          element.addEventListener("loadedmetadata", () => { window.clearTimeout(timeout); resolve(); }, { once: true });
        });
      }
      if (cancelled || !cameraAllowed.current) return;
      const track = media.getVideoTracks()[0];
      let capabilities: CameraCapabilities | undefined;
      try { capabilities = track?.getCapabilities?.() as CameraCapabilities | undefined; }
      catch { /* Some Safari cameras do not expose optional controls. */ }
      setTorchAvailable(Boolean(capabilities?.torch));
      if (capabilities?.zoom && capabilities.zoom.max > capabilities.zoom.min) {
        setZoomRange({ min: capabilities.zoom.min, max: capabilities.zoom.max });
        let currentZoom = capabilities.zoom.min;
        try { currentZoom = (track.getSettings() as CameraSettings).zoom ?? currentZoom; } catch { /* Use minimum zoom. */ }
        setZoom(currentZoom);
      }
      if (track) track.onended = () => {
        if (cancelled || !cameraAllowed.current) return;
        cameraAllowed.current = false;
        stopCamera();
        show("error", "La cámara se detuvo. Toca Reintentar.");
      };
      show("searching", "Buscando código");
      const canvas = document.createElement("canvas");
      const sample = document.createElement("canvas");
      sample.width = 24; sample.height = 12;
      const context = canvas.getContext("2d", { willReadFrequently: true });
      const sampleContext = sample.getContext("2d", { willReadFrequently: true });
      if (!context) throw new Error("Canvas unavailable");
      let frames = 0;
      let firstFrameAt = Date.now();
      let lowLight = false;
      let stable: StableRead | null = null;
      const scan = () => {
        if (cancelled || !cameraAllowed.current || confirming.current || !video.current || !viewport.current || !guide.current) return;
        const source = video.current;
        if (source.readyState < 2 || !source.videoWidth) {
          frameTimer.current = window.setTimeout(scan, 120);
          return;
        }
        const bounds = viewport.current.getBoundingClientRect();
        const frame = guide.current.getBoundingClientRect();
        const roi = sourceRegion(source.videoWidth, source.videoHeight, bounds.width, bounds.height, {
          x: frame.left - bounds.left, y: frame.top - bounds.top, width: frame.width, height: frame.height,
        });
        const width = Math.min(1440, roi.width);
        const targetWidth = Math.max(1, Math.round(width));
        const targetHeight = Math.max(1, Math.round(roi.height * targetWidth / roi.width));
        if (canvas.width !== targetWidth) canvas.width = targetWidth;
        if (canvas.height !== targetHeight) canvas.height = targetHeight;
        context.filter = "none";
        context.drawImage(source, roi.x, roi.y, roi.width, roi.height, 0, 0, canvas.width, canvas.height);
        frames++;
        let detected = "";
        try { detected = instance.decodeFromCanvas(canvas).getText(); } catch { /* Continue scanning. */ }
        if (!detected && frames % 3 === 0 && "filter" in context) {
          context.filter = "contrast(1.55) brightness(1.08)";
          context.drawImage(source, roi.x, roi.y, roi.width, roi.height, 0, 0, canvas.width, canvas.height);
          try { detected = instance.decodeFromCanvas(canvas).getText(); } catch { /* Try the next frame. */ }
        }
        if (!detected && frames % 8 === 0) {
          const visibleWidth = Math.min(1200, source.videoWidth);
          canvas.width = visibleWidth;
          canvas.height = Math.round(source.videoHeight * visibleWidth / source.videoWidth);
          context.filter = "none";
          context.drawImage(source, 0, 0, canvas.width, canvas.height);
          try { detected = instance.decodeFromCanvas(canvas).getText(); } catch { /* Guide remains the priority. */ }
        }
        if (detected) {
          stable = observeCode(stable, detected, Date.now());
          show("detected", stable.hits >= 2 ? "Código detectado · mantén firme" : "Código detectado");
          if (stable.hits >= 3) {
            confirming.current = true;
            cameraAllowed.current = false;
            stopCamera();
            confirmTimer.current = window.setTimeout(() => void accept(detected), 170);
            return;
          }
        } else {
          if (frames % 9 === 0 && sampleContext) {
            sampleContext.drawImage(source, roi.x, roi.y, roi.width, roi.height, 0, 0, sample.width, sample.height);
            const pixels = sampleContext.getImageData(0, 0, sample.width, sample.height).data;
            let light = 0;
            for (let i = 0; i < pixels.length; i += 4) light += pixels[i] * .2126 + pixels[i + 1] * .7152 + pixels[i + 2] * .0722;
            lowLight = light / (pixels.length / 4) < 62;
          }
          if (stable && Date.now() - stable.lastAt > 1100) stable = null;
          const elapsed = Date.now() - firstFrameAt;
          if (elapsed > 3200 && lowLight) show("light", "Más luz para leer las barras");
          else if (elapsed > 3800) show("closer", "Acércalo y mantén el código dentro del marco");
          else if (!stable) show("searching", "Buscando código");
        }
        frameTimer.current = window.setTimeout(scan, 115);
      };
      frameTimer.current = window.setTimeout(scan, 100);
      firstFrameAt = Date.now();
    })().catch(error => {
      if (!cancelled) { stopCamera(); show("error", cameraError(error)); }
    });
    return () => {
      cancelled = true;
      cameraAllowed.current = false;
      stopCamera();
      if (confirmTimer.current !== null) window.clearTimeout(confirmTimer.current);
    };
    // Each attempt owns its stream and frame loop. Callback props are held in refs.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [attempt]);

  useEffect(() => {
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const keyDown = (event: KeyboardEvent) => { if (event.key === "Escape") onCloseRef.current(); };
    window.addEventListener("keydown", keyDown);
    return () => { document.body.style.overflow = previousOverflow; window.removeEventListener("keydown", keyDown); };
  }, []);

  async function toggleTorch() {
    const track = stream.current?.getVideoTracks()[0];
    if (!track) return;
    try {
      await track.applyConstraints({ advanced: [{ torch: !torchOn } as MediaTrackConstraintSet] });
      setTorchOn(value => !value);
    } catch { setTorchAvailable(false); }
  }

  async function toggleZoom() {
    const track = stream.current?.getVideoTracks()[0];
    if (!track || !zoomRange) return;
    const target = zoom > zoomRange.min + .25 ? zoomRange.min : Math.min(2, zoomRange.max);
    try {
      await track.applyConstraints({ advanced: [{ zoom: target } as MediaTrackConstraintSet] });
      setZoom(target);
    } catch { setZoomRange(null); }
  }

  async function readImage(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file || inFlight.current) return;
    if (file.size > 12 * 1024 * 1024) { show("error", "La imagen supera 12 MB. Elige una foto más pequeña."); return; }
    cameraAllowed.current = false;
    stopCamera();
    inFlight.current = true;
    setUnknownCode("");
    show("adding", "Leyendo la imagen");
    const url = URL.createObjectURL(file);
    try {
      const instance = reader.current ?? await readerForStore();
      reader.current = instance;
      const image = new Image();
      image.src = url;
      await image.decode();
      const code = decodePhoto(instance, image);
      inFlight.current = false;
      await accept(code);
    } catch {
      show("error", "No se leyó el código. Prueba otra foto con buena luz.");
    } finally {
      inFlight.current = false;
      URL.revokeObjectURL(url);
    }
  }

  const retry = () => { cameraAllowed.current = false; stopCamera(); setAttempt(value => value + 1); };
  const manual = () => { onManual(unknownCode); onClose(); };
  const success = cue.kind === "added" || cue.kind === "detected";

  return <div className="sale-camera-backdrop" onMouseDown={event => { if (event.target === event.currentTarget) onClose(); }}>
    <section className="sale-camera" role="dialog" aria-modal="true" aria-labelledby="sale-camera-title">
      <header className="sale-camera__head">
        <div><span className="sale-camera__eyebrow">VENTAS</span><h2 id="sale-camera-title">Escanear producto</h2></div>
        <button type="button" className="sale-camera__close" aria-label="Cerrar escáner" onClick={onClose} autoFocus><X size={23} /></button>
      </header>
      <div className="sale-camera__viewport" ref={viewport}>
        <video ref={video} className="sale-camera__video" autoPlay muted playsInline aria-label="Vista previa de la cámara" />
        <div className="sale-camera__shade" aria-hidden="true" />
        <div className={`sale-camera__guide${success ? " sale-camera__guide--success" : ""}`} ref={guide} aria-hidden="true">
          <span className="sale-camera__corner sale-camera__corner--tl" /><span className="sale-camera__corner sale-camera__corner--tr" />
          <span className="sale-camera__corner sale-camera__corner--bl" /><span className="sale-camera__corner sale-camera__corner--br" />
          <span className="sale-camera__scanline" />
        </div>
        <span className="sale-camera__guide-label">Coloca el código dentro del marco</span>
        <div className="sale-camera__tools">
          {torchAvailable && <button type="button" className={`sale-camera__tool${torchOn ? " is-active" : ""}`} onClick={() => void toggleTorch()} aria-label={torchOn ? "Apagar linterna" : "Encender linterna"} aria-pressed={torchOn}><Flashlight size={20} /></button>}
          {zoomRange && <button type="button" className="sale-camera__tool sale-camera__zoom" onClick={() => void toggleZoom()} aria-label={`Cambiar zoom, actual ${zoom.toFixed(1)} aumentos`}><ZoomIn size={18} />{zoom.toFixed(1)}×</button>}
        </div>
        <div className={`sale-camera__status sale-camera__status--${cue.kind}`} role="status" aria-live="polite">
          {cue.kind === "added" ? <Check size={20} /> : cue.kind === "error" || cue.kind === "not-found"
            ? <CircleAlert size={20} /> : cue.kind === "light" ? <Flashlight size={20} /> : <ScanLine size={20} />}
          <span>{cue.text}</span>
        </div>
        {unknownCode && <button type="button" className="sale-camera__unknown" onClick={manual}><Keyboard size={18} /> Buscar {unknownCode} manualmente</button>}
      </div>
      <footer className="sale-camera__footer">
        <div className="sale-camera__footer-head"><strong>Otras formas de buscar</strong></div>
        <div className="sale-camera__actions">
          <label className="sale-camera__action" htmlFor="sale-camera-photo"><Camera size={22} /><span>Tomar foto</span></label>
          <input id="sale-camera-photo" className="sale-camera__file" type="file" accept="image/*" capture="environment" onChange={event => void readImage(event)} />
          <label className="sale-camera__action" htmlFor="sale-camera-gallery"><ImagePlus size={22} /><span>Galería</span></label>
          <input id="sale-camera-gallery" className="sale-camera__file" type="file" accept="image/*" onChange={event => void readImage(event)} />
          <button type="button" className="sale-camera__action" onClick={manual}><Keyboard size={22} /><span>Escribir código</span></button>
        </div>
        {(cue.kind === "error" || cue.kind === "not-found") && <button type="button" className="sale-camera__retry" onClick={retry}><RotateCw size={17} /> Reintentar cámara</button>}
      </footer>
    </section>
  </div>;
}
