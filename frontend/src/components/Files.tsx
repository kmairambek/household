import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  ChevronLeft,
  ChevronRight,
  Download,
  ExternalLink,
  FileText,
  FileX,
  Film,
  Image,
  Music,
  Pencil,
  X,
} from "lucide-react";
import { t } from "../i18n";
import { isTelegram } from "../telegram";
import {
  fileAddress,
  filesOf,
  holdsPictures,
  isPicture,
  openOutside,
} from "../files";
import { format } from "../utils";
import type {
  FieldDef,
  FileItem,
  RecordItem,
  Resource,
  TypeDef,
} from "../types";

const icons = {
  image: Image,
  video: Film,
  audio: Music,
  pdf: FileText,
  text: FileText,
};

/** A small picture of a file, or a sign for its kind when there is none to show. */
export function FilePicture({
  file,
  large = false,
}: {
  file: FileItem;
  /** Also shows the first moment of a video, which costs a request of its own. */
  large?: boolean;
}) {
  const [failed, setFailed] = useState(false);
  const Kind = file.missing ? FileX : icons[file.kind];
  if (file.missing || failed || (file.kind === "video" && !large))
    return (
      <span className="file-sign">
        <Kind size={large ? 30 : 18} />
      </span>
    );
  if (file.kind === "image")
    return (
      <img
        src={fileAddress(file, "thumb")}
        alt=""
        loading="lazy"
        decoding="async"
        draggable={false}
        onError={() => setFailed(true)}
      />
    );
  if (file.kind === "video")
    return (
      <>
        <video
          src={`${fileAddress(file, "view")}#t=0.5`}
          preload="metadata"
          muted
          playsInline
          tabIndex={-1}
          onError={() => setFailed(true)}
        />
        <span className="file-badge">
          <Film size={14} />
        </span>
      </>
    );
  return (
    <span className="file-sign">
      <Kind size={large ? 30 : 18} />
    </span>
  );
}

export type Shown = {
  file: FileItem;
  /** The entry it belongs to, when the viewer can go there. */
  title?: string;
  onOpen?: () => void;
};

/** One file at a time, as large as the screen allows. */
export function FileViewer({
  items,
  start,
  onClose,
}: {
  items: Shown[];
  start: number;
  onClose: () => void;
}) {
  const [index, setIndex] = useState(start);
  const box = useRef<HTMLDivElement>(null);
  const close = useRef(onClose);
  close.current = onClose;
  const count = items.length;
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    box.current?.querySelector<HTMLElement>("[data-close]")?.focus();
    // Before any other listener: an open form behind this must not close as well.
    const onKey = (event: KeyboardEvent) => {
      const media = (event.target as HTMLElement).closest?.("video, audio");
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopImmediatePropagation();
        close.current();
      } else if (event.key === "ArrowRight" && !media)
        setIndex((now) => Math.min(now + 1, count - 1));
      else if (event.key === "ArrowLeft" && !media)
        setIndex((now) => Math.max(now - 1, 0));
      else if (event.key === "Tab") {
        event.stopImmediatePropagation();
        const all = Array.from(
          box.current?.querySelectorAll<HTMLElement>(
            "button:not(:disabled), a[href], video, audio, iframe",
          ) ?? [],
        );
        const edge = event.shiftKey ? all[0] : all.at(-1);
        if (document.activeElement === edge) {
          event.preventDefault();
          (event.shiftKey ? all.at(-1) : all[0])?.focus();
        }
      }
    };
    window.addEventListener("keydown", onKey, true);
    return () => {
      window.removeEventListener("keydown", onKey, true);
      previous?.focus();
    };
  }, [count]);
  const { file, title, onOpen } = items[Math.min(index, count - 1)];
  const [broken, setBroken] = useState("");
  const onError = () => setBroken(file.key);
  const view = fileAddress(file, "view");
  const download = fileAddress(file, "download");
  const framed = file.kind === "pdf" || file.kind === "text";
  const wide = window.matchMedia?.("(min-width: 900px)").matches;
  return createPortal(
    <div
      className="file-viewer"
      role="dialog"
      aria-modal="true"
      aria-label={title || file.filename}
      ref={box}
      onClick={(event) => {
        // React passes clicks on to whatever this was opened from.
        event.stopPropagation();
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <header>
        <div>
          {title && <strong>{title}</strong>}
          <span>{file.filename}</span>
        </div>
        {count > 1 && (
          <span className="file-count">
            {t("file.position", { index: index + 1, count })}
          </span>
        )}
        {onOpen && (
          <button
            className="icon-button"
            aria-label={t("file.open_entry")}
            title={t("file.open_entry")}
            onClick={() => {
              onClose();
              onOpen();
            }}
          >
            <Pencil size={19} />
          </button>
        )}
        {!file.missing && (
          <a
            className="icon-button"
            href={download}
            download={file.filename}
            aria-label={t("file.download", { name: file.filename })}
            title={t("file.download", { name: file.filename })}
            onClick={(event) => openOutside(event, download)}
          >
            <Download size={19} />
          </a>
        )}
        <button
          className="icon-button"
          data-close
          aria-label={t("file.close")}
          onClick={onClose}
        >
          <X size={22} />
        </button>
      </header>
      <div className="file-stage" key={file.key}>
        {file.missing ? (
          <p>{t("file.gone")}</p>
        ) : broken === file.key ? (
          <p role="alert">{t("file.cannot_show")}</p>
        ) : file.kind === "image" ? (
          <img src={view} alt={title || file.filename} onError={onError} />
        ) : file.kind === "video" ? (
          <video
            src={view}
            controls
            playsInline
            preload="metadata"
            onError={onError}
          />
        ) : file.kind === "audio" ? (
          <audio src={view} controls preload="metadata" onError={onError} />
        ) : (
          framed &&
          wide &&
          !isTelegram() && <iframe src={view} title={file.filename} />
        )}
        {framed && !file.missing && (
          <a
            className="button secondary"
            href={view}
            target="_blank"
            rel="noopener"
            onClick={(event) => openOutside(event, view)}
          >
            <ExternalLink size={16} />
            {t("file.new_tab")}
          </a>
        )}
      </div>
      {file.scanned === false && (
        <p className="file-warning">{t("file.not_scanned")}</p>
      )}
      {count > 1 && (
        <>
          <button
            className="file-step before"
            aria-label={t("file.previous")}
            disabled={index === 0}
            onClick={() => setIndex(index - 1)}
          >
            <ChevronLeft size={26} />
          </button>
          <button
            className="file-step after"
            aria-label={t("file.next")}
            disabled={index === count - 1}
            onClick={() => setIndex(index + 1)}
          >
            <ChevronRight size={26} />
          </button>
        </>
      )}
    </div>,
    document.body,
  );
}

/** The files of one value as small pictures. Each opens the viewer. */
export function FileThumbs({
  files,
  most = 3,
}: {
  files: FileItem[];
  most?: number;
}) {
  const [open, setOpen] = useState<number | null>(null);
  if (!files.length) return <>—</>;
  return (
    <span className="file-thumbs">
      {files.slice(0, most).map((file, index) => (
        <button
          type="button"
          key={file.key}
          aria-label={t("file.open", { name: file.filename })}
          title={file.filename}
          onClick={() => setOpen(index)}
        >
          <FilePicture file={file} />
        </button>
      ))}
      {files.length > most && (
        <button
          type="button"
          className="file-more"
          aria-label={t("file.count", { count: files.length })}
          onClick={() => setOpen(most)}
        >
          {t("file.more", { count: files.length - most })}
        </button>
      )}
      {open !== null && (
        <FileViewer
          items={files.map((file) => ({ file }))}
          start={open}
          onClose={() => setOpen(null)}
        />
      )}
    </span>
  );
}

/** The first picture of an entry, for a card. */
export function coverOf(fields: FieldDef[], record: RecordItem) {
  return fields
    .filter(holdsPictures)
    .flatMap((field) => filesOf(record, field.key))
    .find((file) => !file.missing && file.kind === "image");
}

/** Entries as pictures. The viewer walks through all of them, not only one entry. */
export function Gallery({
  type,
  fields,
  rows,
  onEdit,
}: {
  type: Resource<TypeDef>;
  fields: FieldDef[];
  rows: RecordItem[];
  onEdit: (type: Resource<TypeDef>, record: RecordItem) => void;
}) {
  const [open, setOpen] = useState<number | null>(null);
  const field = fields.find(holdsPictures);
  const shown: Shown[] = [];
  const tiles = rows.map((record) => {
    const title = format(record.body.data[type.body.title_field]);
    const pictures = field ? filesOf(record, field.key).filter(isPicture) : [];
    const first = shown.length;
    for (const file of pictures)
      shown.push({ file, title, onOpen: () => onEdit(type, record) });
    return { record, title, pictures, first };
  });
  return (
    <>
      <ul className="gallery">
        {tiles.map(({ record, title, pictures, first }) => (
          <li key={record.key}>
            <button
              onClick={() =>
                pictures.length ? setOpen(first) : onEdit(type, record)
              }
            >
              <span className="gallery-picture">
                {pictures.length ? (
                  <FilePicture file={pictures[0]} large />
                ) : (
                  <span className="file-sign">
                    <Image size={30} />
                  </span>
                )}
                {pictures.length > 1 && (
                  <span className="file-badge end">{pictures.length}</span>
                )}
              </span>
              <strong>{title}</strong>
            </button>
          </li>
        ))}
      </ul>
      {open !== null && shown[open] && (
        <FileViewer items={shown} start={open} onClose={() => setOpen(null)} />
      )}
    </>
  );
}
