import { useCallback, useEffect, useState } from "react";
import type { ImageItem, ImageResolution, ImagesStatus } from "../bridge/types";
import { useSam } from "../state";
import { Loader } from "../components/Loader";
import { Notice } from "../components/primitives";

const RESOLUTIONS: ImageResolution[] = ["1024x1024", "768x768", "1024x768", "768x1024", "512x512"];
const RUNTIME_LABEL: Record<ImagesStatus["runtime"], string> = {
  not_installed: "Not installed",
  installing: "Installing…",
  ready: "Ready",
  error: "Install failed",
};
const STEP_LABEL: Record<string, string> = {
  runtime: "Installing the runtime",
  model: "Downloading the model",
  verify: "Verifying files",
};

/**
 * Create → Image. Local Creative Mode is the owner's switch for ON-DEVICE
 * image generation: nothing is sent to a hosted image service, it never
 * turns itself on, and another provider's refusal never routes here.
 */
export function CreateView() {
  const { bridge, identity } = useSam();
  const [status, setStatus] = useState<ImagesStatus | null>(null);
  const [prompt, setPrompt] = useState("");
  const [note, setNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const guest = identity?.guest.active === true;

  const load = useCallback(async () => {
    try { setStatus(await bridge.images()); }
    catch { setNote("Create couldn't load. Try again."); }
  }, [bridge]);
  useEffect(() => { void load(); }, [load]);

  const working = status?.job === "running" || status?.runtime === "installing";
  useEffect(() => {
    if (!working) return;
    const timer = window.setInterval(() => void load(), 1500);
    return () => window.clearInterval(timer);
  }, [working, load]);

  const act = async (work: () => Promise<ImagesStatus>) => {
    setBusy(true);
    try {
      const next = await work();
      setStatus(next);
      setNote(next.message ?? (next.saved_to ? `Saved to ${next.saved_to}` : null));
    } catch { setNote("That didn't work. Try again."); }
    finally { setBusy(false); }
  };

  if (status === null) {
    return (
      <section className="glass panel" aria-labelledby="create-h">
        <h2 id="create-h">Create → Image</h2>
        {note ? (
          <>
            <Notice tone="danger">{note}</Notice>
            <button type="button" className="btn small" onClick={() => void load()}>Try again</button>
          </>
        ) : (
          <Loader />
        )}
      </section>
    );
  }
  if (!status.available) {
    return (
      <section className="glass panel" aria-labelledby="create-h">
        <h2 id="create-h">Create → Image</h2>
        <p className="muted">On-device image generation isn't available in this build.</p>
      </section>
    );
  }
  const model = status.model;
  const ready = status.runtime === "ready";
  const disabled = busy || guest;
  const canGenerate = ready && status.creative_mode && !working && prompt.trim().length >= 3;

  return (
    <div className="create-view">
      <section className="glass panel" aria-labelledby="create-h">
        <div className="create-head">
          <h2 id="create-h">Create → Image</h2>
          <span className="badge on-device" title="Generated on this Mac; nothing is uploaded">ON DEVICE</span>
        </div>
        <label className="apps-toggle create-mode">
          <input
            type="checkbox"
            checked={status.creative_mode}
            disabled={disabled}
            onChange={(e) => void act(() => bridge.imageAction(e.target.checked ? "creative_on" : "creative_off"))}
          />
          <span>
            <strong>Local Creative Mode</strong>
            <span className="muted small">
              {" "}Creates images on this Mac with a local model. Nothing goes to a hosted image service. It stays
              off until you turn it on, and Sam's content rules still apply. Images can't control your Mac.
            </span>
          </span>
        </label>

        <dl className="about-list create-facts" aria-label="Image model">
          <dt>Model</dt>
          <dd>{model ? model.name : "—"}</dd>
          <dt>Runtime</dt>
          <dd>{status.runtime_name} {status.runtime_version} · {RUNTIME_LABEL[status.runtime]}</dd>
          <dt>Resolution</dt>
          <dd>
            <select
              aria-label="Resolution"
              value={status.resolution}
              disabled={disabled || working}
              onChange={(e) => setStatus({ ...status, resolution: e.target.value as ImageResolution })}
            >
              {RESOLUTIONS.map((r) => <option key={r} value={r}>{r.replace("x", " × ")}</option>)}
            </select>
          </dd>
          <dt>Status</dt>
          <dd role="status" aria-live="polite">
            {status.job === "running"
              ? `Creating… ${status.job_seconds ?? 0} s`
              : status.job === "failed"
                ? `Failed (${status.job_reason ?? "error"})`
                : status.job === "cancelled" ? "Stopped" : ready ? "Idle" : RUNTIME_LABEL[status.runtime]}
          </dd>
        </dl>

        {!ready && model ? (
          <div className="create-install">
            <p className="small">
              <strong>{model.name}</strong> · {model.version} · download {model.size_gb} GB · needs about {model.ram_gb} GB RAM
              {status.free_disk_gb !== null ? ` · ${status.free_disk_gb} GB free` : ""}
            </p>
            <p className="muted small">
              License: {model.license}. {model.license_note} Source: <bdi dir="ltr">{model.source}@{model.revision.slice(0, 7)}</bdi>{" "}
              (pinned). Runtime: {status.runtime_name} {status.runtime_version}, installed into Sam's own folder.
            </p>
            {status.runtime === "installing" ? (
              <p role="status">
                {STEP_LABEL[status.install_step ?? ""] ?? "Installing"}
                {status.install_progress !== null ? ` · ${Math.round(status.install_progress * 100)}%` : "…"}
              </p>
            ) : (
              <button type="button" className="btn" disabled={disabled}
                onClick={() => void act(() => bridge.imageAction("install"))}>
                Install ({model.size_gb} GB)
              </button>
            )}
            {status.install_error ? <p className="small">The install stopped ({status.install_error}). You can try again.</p> : null}
          </div>
        ) : null}

        <form
          className="create-form"
          onSubmit={(e) => {
            e.preventDefault();
            if (!canGenerate) return;
            void act(() => bridge.generateImage(prompt.trim(), status.resolution));
          }}
        >
          <textarea
            aria-label="Describe the image"
            placeholder="Describe the image, for example: a simple blue robot waving, soft studio light"
            maxLength={600}
            rows={3}
            value={prompt}
            disabled={disabled || !ready || !status.creative_mode}
            onChange={(e) => setPrompt(e.target.value)}
          />
          <div className="create-actions">
            <button type="submit" className="btn primary" disabled={disabled || !canGenerate}>Generate</button>
            <button type="button" className="btn" disabled={disabled || status.job !== "running"}
              onClick={() => void act(() => bridge.imageAction("cancel"))}>Stop</button>
          </div>
          {!status.creative_mode ? <p className="muted small">Turn on Local Creative Mode to create images.</p> : null}
        </form>
        {note ? <p role="status">{note}</p> : null}
      </section>

      <section className="glass panel" aria-labelledby="gallery-h">
        <h3 id="gallery-h">Your images</h3>
        <p className="muted small">Stored only in Sam's folder on this Mac. Save As copies an image to Pictures/Sam.</p>
        {status.images.length === 0 ? <p className="muted">No images yet.</p> : null}
        <ul className="create-gallery" aria-label="Generated images">
          {status.images.map((item) => (
            <GalleryItem
              key={item.image_id}
              item={item}
              disabled={disabled || working}
              onSave={() => void act(() => bridge.imageAction("save", item.image_id))}
              onRegenerate={() => void act(() => bridge.generateImage(item.prompt, undefined, item.image_id))}
              onDelete={() => void act(() => bridge.imageAction("delete", item.image_id))}
            />
          ))}
        </ul>
      </section>
    </div>
  );
}

function GalleryItem({
  item, disabled, onSave, onRegenerate, onDelete,
}: {
  item: ImageItem;
  disabled: boolean;
  onSave: () => void;
  onRegenerate: () => void;
  onDelete: () => void;
}) {
  const { bridge } = useSam();
  const [src, setSrc] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    void bridge.imageData(item.image_id).then((d) => { if (live) setSrc(d.data_url); }).catch(() => undefined);
    return () => { live = false; };
  }, [bridge, item.image_id]);
  const when = new Date(item.created_at);
  return (
    <li className="create-item">
      {src ? <img src={src} alt={item.prompt} width={item.width} height={item.height} /> : <div className="create-placeholder" aria-hidden="true" />}
      <p className="small create-prompt">{item.prompt}</p>
      <p className="muted small">
        {item.model} · {item.width}×{item.height} · {item.seconds} s · {Number.isNaN(when.getTime()) ? item.created_at : when.toLocaleString()}
      </p>
      <span className="create-item-actions">
        <button type="button" className="btn small" disabled={disabled} onClick={onSave} aria-label={`Save As: ${item.prompt}`}>Save As</button>
        <button type="button" className="btn small" disabled={disabled} onClick={onRegenerate} aria-label={`Regenerate: ${item.prompt}`}>Regenerate</button>
        <button type="button" className="btn small" disabled={disabled} onClick={onDelete} aria-label={`Delete local result: ${item.prompt}`}>Delete</button>
      </span>
    </li>
  );
}
