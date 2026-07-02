"use client";

import { forwardRef } from "react";

import { cn } from "@/utils/cn";

interface TextFieldProps extends React.InputHTMLAttributes<HTMLInputElement> {
  label: string;
  error?: string;
  hint?: string;
}

export const TextField = forwardRef<HTMLInputElement, TextFieldProps>(
  ({ label, error, hint, className, id, ...props }, ref) => {
    const inputId = id ?? props.name ?? label;
    const descriptionId = `${inputId}-description`;

    return (
      <label className="block" htmlFor={inputId}>
        <span className="mb-2 block text-sm font-medium text-[var(--foreground)]">{label}</span>
        <input
          ref={ref}
          id={inputId}
          aria-invalid={Boolean(error)}
          aria-describedby={error || hint ? descriptionId : undefined}
          className={cn(
            "h-11 w-full rounded-lg border border-[var(--border)] bg-[var(--surface)] px-3 text-sm text-[var(--foreground)] outline-none transition placeholder:text-[var(--muted-foreground)] focus:border-[var(--accent)] focus:ring-4 focus:ring-[var(--accent-ring)]",
            error && "border-[var(--danger)] focus:border-[var(--danger)] focus:ring-[var(--danger-ring)]",
            className,
          )}
          {...props}
        />
        {error ? (
          <span id={descriptionId} className="mt-1.5 block text-sm text-[var(--danger)]">
            {error}
          </span>
        ) : hint ? (
          <span id={descriptionId} className="mt-1.5 block text-sm text-[var(--muted-foreground)]">
            {hint}
          </span>
        ) : null}
      </label>
    );
  },
);

TextField.displayName = "TextField";
