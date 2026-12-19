"use client";

import React from "react";
import { Ban, CheckCircle2, FileText, RotateCcw, Upload } from "lucide-react";
import { cn } from "@/lib/utils";

export interface ImportDropzoneProps {
  file: File | null;
  fileInputRef: React.RefObject<HTMLInputElement | null>;
  validating: boolean;
  fileSizeError: { size_mb: number } | null;
  validationResult: { valid: boolean; detected_format?: string } | null;
  isFileRejected: boolean;
  isReadyForIngestion: boolean;
  isDragging: boolean;
  onDragOver: (event: React.DragEvent<HTMLDivElement>) => void;
  onDragLeave: (event: React.DragEvent<HTMLDivElement>) => void;
  onDrop: (event: React.DragEvent<HTMLDivElement>) => void;
  onClick: () => void;
  onFileInputChange: (event: React.ChangeEvent<HTMLInputElement>) => void;
}

/** Professional upload area for the Data Import workflow. */
export function ImportDropzone({
  file,
  fileInputRef,
  validating,
  fileSizeError,
  validationResult,
  isFileRejected,
  isReadyForIngestion,
  isDragging,
  onDragOver,
  onDragLeave,
  onDrop,
  onClick,
  onFileInputChange,
}: ImportDropzoneProps) {
  return (
    <div
      onDragOver={onDragOver}
      onDragLeave={onDragLeave}
      onDrop={onDrop}
      onClick={onClick}
      onKeyDown={(event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          onClick();
        }
      }}
      role="button"
      tabIndex={0}
      aria-label="Upload transaction dataset file"
      className={cn(
        "flex cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed px-5 py-9 text-center transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50",
        isDragging
          ? "border-primary bg-primary/5"
          : isFileRejected
            ? "border-danger/50 bg-danger/5"
            : isReadyForIngestion
              ? "border-success/50 bg-success/5"
              : file
                ? "border-info/40 bg-info/5"
                : "border-border bg-muted/20 hover:border-muted-foreground/40 hover:bg-hover/60"
      )}
    >
      <input
        ref={fileInputRef}
        type="file"
        accept=".csv,.json"
        className="hidden"
        onChange={onFileInputChange}
      />

      <div
        className={cn(
          "mb-3 flex h-12 w-12 items-center justify-center rounded-xl",
          isFileRejected
            ? "bg-danger/10 text-danger"
            : isReadyForIngestion
              ? "bg-success/10 text-success"
              : "bg-card text-muted-foreground shadow-xs"
        )}
      >
        {isFileRejected ? (
          <Ban className="h-5 w-5" aria-hidden="true" />
        ) : isReadyForIngestion ? (
          <CheckCircle2 className="h-5 w-5" aria-hidden="true" />
        ) : file ? (
          <FileText className="h-5 w-5" aria-hidden="true" />
        ) : (
          <Upload className="h-5 w-5" aria-hidden="true" />
        )}
      </div>

      {file ? (
        <div className="space-y-1">
          <p className="text-sm font-medium text-foreground">{file.name}</p>
          {validating ? (
            <p className="flex items-center justify-center gap-1.5 text-xs text-info">
              <RotateCcw className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              Inspecting schema and validating boundaries...
            </p>
          ) : fileSizeError ? (
            <p className="text-xs font-medium text-danger">
              {fileSizeError.size_mb} MB — rejected: file too large (max 250 MB)
            </p>
          ) : validationResult && !validationResult.valid ? (
            <p className="text-xs font-medium text-danger">
              {(file.size / (1024 * 1024)).toFixed(2)} MB — rejected: schema validation failed
            </p>
          ) : isReadyForIngestion ? (
            <p className="text-xs font-medium text-success">
              {(file.size / (1024 * 1024)).toFixed(2)} MB — Ready for Ingestion ({validationResult?.detected_format})
            </p>
          ) : (
            <p className="text-xs text-muted-foreground">{(file.size / (1024 * 1024)).toFixed(2)} MB</p>
          )}
        </div>
      ) : (
        <div>
          <p className="text-sm font-medium text-foreground">
            Drag and drop a transaction file here, or <span className="text-primary underline">browse</span>
          </p>
          <p className="mt-1 text-xs text-muted-foreground">CSV or JSON, up to 250 MB</p>
        </div>
      )}
    </div>
  );
}
