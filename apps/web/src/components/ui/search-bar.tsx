import * as React from "react";
import { Search, X } from "lucide-react";
import { Input } from "@/components/ui/input";

export interface SearchBarProps extends Omit<React.InputHTMLAttributes<HTMLInputElement>, "onChange"> {
  value: string;
  onValueChange: (value: string) => void;
  containerClassName?: string;
}

/** Search input with icon and accessible clear button. */
export function SearchBar({ value, onValueChange, placeholder = "Search...", containerClassName, ...props }: SearchBarProps) {
  return (
    <div className={containerClassName ?? "relative w-full sm:w-72"}>
      <Input
        placeholder={placeholder}
        value={value}
        onChange={(event) => onValueChange(event.target.value)}
        icon={<Search className="h-4 w-4" />}
        className={value ? "pr-9" : undefined}
        {...props}
      />
      {value && (
        <button
          type="button"
          onClick={() => onValueChange("")}
          aria-label="Clear search"
          className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded-md p-1 text-muted-foreground hover:bg-hover hover:text-foreground"
        >
          <X className="h-3.5 w-3.5" aria-hidden="true" />
        </button>
      )}
    </div>
  );
}
