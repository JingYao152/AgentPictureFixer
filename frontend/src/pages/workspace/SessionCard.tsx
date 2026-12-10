import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Clock, Trash2 } from "lucide-react";
import type { MouseEvent } from "react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { deleteSessionApiSessionsSessionIdDelete } from "../../api/generated/sdk.gen";
import type { SessionListItem } from "../../api/generated/types.gen";
import { ConfirmDialog } from "../../components/ui/ConfirmDialog";
import { resolveErrorMessage } from "../../i18n/errorMessage";

interface SessionCardProps {
  session: SessionListItem;
}

export function SessionCard({ session }: SessionCardProps) {
  const queryClient = useQueryClient();
  const { t } = useTranslation();
  const [isConfirmOpen, setIsConfirmOpen] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  const deleteMutation = useMutation({
    mutationFn: async () => {
      const res = await deleteSessionApiSessionsSessionIdDelete({
        path: { session_id: session.id },
      });
      if (res.error) throw res.error;
      return res.data;
    },
    onSuccess: () => {
      setIsConfirmOpen(false);
      queryClient.invalidateQueries({ queryKey: ["sessions"] });
    },
    onError: (error: unknown) => {
      setIsConfirmOpen(false);
      setDeleteError(resolveErrorMessage(error, "workspace.deleteFailed"));
    },
  });

  const handleDelete = (e: MouseEvent) => {
    e.stopPropagation();
    e.preventDefault();
    setDeleteError(null);
    setIsConfirmOpen(true);
  };

  const formattedDate = new Date(session.updated_at).toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });

  return (
    <div className="group relative flex flex-col overflow-hidden rounded-2xl border border-[var(--color-border)] bg-[var(--color-glass-surface)] transition-all hover:border-[var(--color-border-strong)] hover:bg-[var(--color-glass-elevated)] hover:shadow-xl active:scale-[0.99]">
      {/* Thumbnail */}
      <Link
        to={`/editor/${session.id}`}
        className="relative block aspect-video w-full overflow-hidden bg-[var(--color-canvas-bg)]"
      >
        {session.preview_url ? (
          <img
            src={session.preview_url}
            alt={session.title}
            className="h-full w-full object-cover transition-transform duration-300 group-hover:scale-105"
            loading="lazy"
          />
        ) : (
          <div className="flex h-full w-full items-center justify-center bg-gradient-to-br from-[var(--color-surface-muted)] to-[var(--color-canvas-bg)] text-[var(--color-text-tertiary)]">
            <span className="text-3xl font-light">⌘</span>
          </div>
        )}
      </Link>

      {/* Delete Action Button */}
      <div className="absolute top-2 right-2 z-10 opacity-0 transition-opacity group-hover:opacity-100">
        <button
          type="button"
          onClick={handleDelete}
          title={t("workspace.deleteProject")}
          className="flex h-8 w-8 items-center justify-center rounded-lg bg-[var(--color-backdrop)] text-[var(--color-text-secondary)] backdrop-blur-md transition-colors hover:bg-[var(--color-danger-text)] hover:text-[var(--color-text-on-accent)]"
        >
          <Trash2 className="h-4 w-4" />
        </button>
      </div>

      {/* Info Bar */}
      <Link to={`/editor/${session.id}`} className="flex flex-col p-4">
        <h3 className="truncate text-sm font-semibold text-[var(--color-text-primary)] group-hover:text-[var(--color-accent-blue)] transition-colors">
          {session.title || t("workspace.untitledProject")}
        </h3>
        <div className="mt-2 flex items-center gap-1.5 text-xs text-[var(--color-text-tertiary)]">
          <Clock className="h-3.5 w-3.5" />
          <span>{formattedDate}</span>
        </div>
        {deleteError && (
          <p role="alert" className="mt-2 text-xs text-[var(--color-danger-text)]">
            {deleteError}
          </p>
        )}
      </Link>

      <ConfirmDialog
        isOpen={isConfirmOpen}
        title={t("workspace.deleteProject")}
        description={t("workspace.deleteConfirm", { title: session.title })}
        confirmLabel={t("workspace.delete")}
        cancelLabel={t("workspace.cancel")}
        isPending={deleteMutation.isPending}
        isDestructive
        onConfirm={() => deleteMutation.mutate()}
        onCancel={() => setIsConfirmOpen(false)}
      />
    </div>
  );
}
