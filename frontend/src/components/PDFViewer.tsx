import { useEffect, useState } from "react";
import { apiFetchBlob } from "../api/client";
import { useSession } from "../api/sessionStore";

export function PDFViewer({ caseId }: { caseId: string }) {
  const session = useSession();
  const [src, setSrc] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    let objectUrl: string | null = null;
    setSrc(null);
    setError(null);
    if (session) {
      apiFetchBlob(`/api/cases/${caseId}/pdf`)
        .then((blob) => {
          objectUrl = URL.createObjectURL(blob);
          if (active) setSrc(objectUrl);
          else URL.revokeObjectURL(objectUrl);
        })
        .catch(() => {
          if (active) setError("Unable to load the authorized PDF.");
        });
    }
    return () => {
      active = false;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [caseId, session]);

  return (
    <div className="h-full flex flex-col">
      <div className="px-4 pt-3 pb-2 flex items-center justify-between shrink-0">
        <div className="text-sm font-semibold text-slate-200">Judgment PDF</div>
        {src && (
          <a
            href={src}
            target="_blank"
            rel="noreferrer"
            className="text-xs text-saffron hover:underline"
          >
            Open in new tab ↗
          </a>
        )}
      </div>
      {src ? (
        <iframe
          src={src}
          className="flex-1 w-full border-0 min-h-0"
          title="Judgment PDF"
        />
      ) : error ? (
        <div className="flex-1 flex items-center justify-center text-risk-overdue text-sm">{error}</div>
      ) : (
        <div className="flex-1 flex items-center justify-center text-slate-400 text-sm">
          Not authenticated
        </div>
      )}
    </div>
  );
}
