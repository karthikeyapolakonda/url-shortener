"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { CalendarDays, Link as LinkIcon, Wand2 } from "lucide-react";
import { useState } from "react";
import { useForm } from "react-hook-form";
import toast from "react-hot-toast";

import { Button } from "@/components/ui/Button";
import { TextField } from "@/components/ui/TextField";
import { ApiError } from "@/lib/api";
import { createLinkSchema } from "@/lib/validation";
import { createLink } from "@/services/links";
import type { LinkOut } from "@/types/api";

interface CreateLinkFormValues {
  url: string;
  custom_code: string;
  expires_in_days: string;
}

export function LinkCreateForm({ onCreated }: { onCreated: (link: LinkOut) => void }) {
  const [submitting, setSubmitting] = useState(false);
  const {
    register,
    reset,
    handleSubmit,
    formState: { errors },
  } = useForm<CreateLinkFormValues>({
    resolver: zodResolver(createLinkSchema),
    defaultValues: {
      url: "",
      custom_code: "",
      expires_in_days: "",
    },
  });

  const onSubmit = handleSubmit(async (values) => {
    const payload = createLinkSchema.parse(values);
    setSubmitting(true);
    try {
      const link = await createLink(payload);
      toast.success("Short link created.");
      reset();
      onCreated(link);
    } catch (error) {
      if (error instanceof ApiError && error.status === 429) {
        toast.error(error.retryAfter ? `Rate limited. Retry in ${error.retryAfter}s.` : error.message);
      } else {
        toast.error(error instanceof ApiError ? error.message : "Could not create link.");
      }
    } finally {
      setSubmitting(false);
    }
  });

  return (
    <form onSubmit={onSubmit} className="glass-panel rounded-lg p-5">
      <div className="mb-5 flex items-start justify-between gap-4">
        <div>
          <h2 className="text-lg font-semibold tracking-normal">Create link</h2>
          <p className="mt-1 text-sm text-[var(--muted-foreground)]">
            Shorten an HTTP(S) URL with optional alias and expiration.
          </p>
        </div>
        <div className="hidden h-10 w-10 items-center justify-center rounded-lg bg-[var(--accent-soft)] text-[var(--accent)] sm:flex">
          <Wand2 className="h-5 w-5" aria-hidden />
        </div>
      </div>

      <div className="grid gap-4 lg:grid-cols-[1.2fr_0.8fr]">
        <div className="relative lg:col-span-2">
          <LinkIcon className="pointer-events-none absolute left-3 top-[42px] h-4 w-4 text-[var(--muted-foreground)]" />
          <TextField
            label="Destination URL"
            type="url"
            inputMode="url"
            placeholder="https://example.com/campaign"
            className="pl-9"
            error={errors.url?.message}
            {...register("url")}
          />
        </div>
        <TextField
          label="Custom alias"
          placeholder="launch_2026"
          error={errors.custom_code?.message}
          hint="Optional, 3-32 letters, numbers, hyphens, or underscores."
          {...register("custom_code")}
        />
        <label className="block">
          <span className="mb-2 flex items-center gap-2 text-sm font-medium text-[var(--foreground)]">
            <CalendarDays className="h-4 w-4 text-[var(--muted-foreground)]" aria-hidden />
            Expiration
          </span>
          <select
            className="h-11 w-full rounded-lg border border-[var(--border)] bg-[var(--surface)] px-3 text-sm text-[var(--foreground)] outline-none transition focus:border-[var(--accent)] focus:ring-4 focus:ring-[var(--accent-ring)]"
            {...register("expires_in_days")}
          >
            <option value="">Never expires</option>
            <option value="7">7 days</option>
            <option value="30">30 days</option>
            <option value="90">90 days</option>
            <option value="365">1 year</option>
            <option value="3650">10 years</option>
          </select>
          {errors.expires_in_days?.message ? (
            <span className="mt-1.5 block text-sm text-[var(--danger)]">
              {errors.expires_in_days.message}
            </span>
          ) : null}
        </label>
      </div>

      <div className="mt-5 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <p className="text-sm text-[var(--muted-foreground)]">Create requests are protected and rate-limited.</p>
        <Button type="submit" loading={submitting} className="sm:min-w-36">
          Shorten URL
        </Button>
      </div>
    </form>
  );
}
