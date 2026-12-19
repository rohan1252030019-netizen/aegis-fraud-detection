import React from "react";
import { Check } from "lucide-react";
import { cn } from "@/lib/utils";

const STEPS = [
  { label: "Upload", hint: "Choose a CSV or JSON file" },
  { label: "Validate", hint: "Check file structure and size" },
  { label: "Map columns", hint: "Match fields to the expected schema" },
  { label: "Review", hint: "Confirm the dataset before processing" },
  { label: "Process", hint: "Run the detection pipeline" },
  { label: "Results", hint: "Review processing summary" },
];

/** Guided data import progress indicator. */
export function ImportStepper({ currentStep }: { currentStep: number }) {
  return (
    <nav aria-label="Data import progress" className="rounded-xl border border-border bg-card p-4 shadow-xs">
      <ol className="flex min-w-full gap-2 overflow-x-auto pb-1 sm:grid sm:grid-cols-3 sm:overflow-visible lg:grid-cols-6">
        {STEPS.map((step, index) => {
          const completed = index < currentStep;
          const active = index === currentStep;
          return (
            <li
              key={step.label}
              aria-current={active ? "step" : undefined}
              className={cn(
                "flex min-w-[138px] items-start gap-2.5 rounded-lg px-2.5 py-2 sm:min-w-0",
                active && "bg-primary/10"
              )}
            >
              <span
                className={cn(
                  "mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full border text-xs font-semibold",
                  completed
                    ? "border-success/30 bg-success/10 text-success"
                    : active
                      ? "border-primary bg-primary text-primary-foreground"
                      : "border-border bg-muted text-muted-foreground"
                )}
                aria-hidden="true"
              >
                {completed ? <Check className="h-3.5 w-3.5" /> : index + 1}
              </span>
              <span className="min-w-0">
                <span
                  className={cn(
                    "block text-[13px] font-medium",
                    active || completed ? "text-foreground" : "text-muted-foreground"
                  )}
                >
                  {step.label}
                  {completed && <span className="sr-only"> (completed)</span>}
                </span>
                <span className="mt-0.5 hidden text-xs leading-4 text-muted-foreground lg:block">
                  {step.hint}
                </span>
              </span>
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
