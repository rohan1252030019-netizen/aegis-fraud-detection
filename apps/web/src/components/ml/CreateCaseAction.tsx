"use client";

import Link from "next/link";
import { FolderPlus, ExternalLink } from "lucide-react";
import { Button } from "@/components/ui/button";

export interface CreateCaseActionProps {
  flagged: boolean;
  caseId?: string | null;
  caseNumber?: string | null;
  pending?: boolean;
  onCreate: () => void;
  label?: string;
  size?: "sm" | "default";
}

export function CreateCaseAction({
  flagged,
  caseId,
  caseNumber,
  pending = false,
  onCreate,
  label = "Create case",
  size = "sm",
}: CreateCaseActionProps) {
  if (caseId) {
    return (
      <Link
        href={`/cases?case_id=${encodeURIComponent(caseId)}`}
        className="inline-flex items-center gap-1 rounded-md border border-indigo-500/40 bg-indigo-950/40 px-2.5 py-1 text-xs font-medium text-indigo-200 hover:bg-indigo-900/50"
      >
        <ExternalLink className="h-3 w-3" aria-hidden="true" />
        Open {caseNumber ? caseNumber : `case #${caseId.slice(0, 8)}`}
      </Link>
    );
  }

  return (
    <Button
      type="button"
      variant="outline"
      size={size}
      disabled={!flagged || pending}
      title={
        !flagged
          ? "Only flagged events above threshold can be promoted to a case"
          : "Create investigation case from this alert"
      }
      onClick={onCreate}
      className="gap-1.5"
    >
      <FolderPlus className="h-3.5 w-3.5" aria-hidden="true" />
      {pending ? "Creating..." : label}
    </Button>
  );
}
