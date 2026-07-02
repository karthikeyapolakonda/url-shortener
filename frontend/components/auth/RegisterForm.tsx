"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { Lock, Mail } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { useForm } from "react-hook-form";
import toast from "react-hot-toast";

import { Button } from "@/components/ui/Button";
import { TextField } from "@/components/ui/TextField";
import { useAuth } from "@/contexts/AuthContext";
import { ApiError } from "@/lib/api";
import { registerSchema, type RegisterInput } from "@/lib/validation";

export function RegisterForm() {
  const { register: createAccount } = useAuth();
  const [submitting, setSubmitting] = useState(false);
  const {
    register,
    handleSubmit,
    formState: { errors },
  } = useForm<RegisterInput>({
    resolver: zodResolver(registerSchema),
    defaultValues: { email: "", password: "", confirmPassword: "" },
  });

  const onSubmit = handleSubmit(async ({ email, password }) => {
    setSubmitting(true);
    try {
      await createAccount({ email, password });
    } catch (error) {
      toast.error(error instanceof ApiError ? error.message : "Could not create account.");
    } finally {
      setSubmitting(false);
    }
  });

  return (
    <form onSubmit={onSubmit} className="space-y-4">
      <div className="relative">
        <Mail className="pointer-events-none absolute left-3 top-[42px] h-4 w-4 text-[var(--muted-foreground)]" />
        <TextField
          label="Email"
          type="email"
          autoComplete="email"
          placeholder="you@example.com"
          className="pl-9"
          error={errors.email?.message}
          {...register("email")}
        />
      </div>
      <div className="relative">
        <Lock className="pointer-events-none absolute left-3 top-[42px] h-4 w-4 text-[var(--muted-foreground)]" />
        <TextField
          label="Password"
          type="password"
          autoComplete="new-password"
          placeholder="At least 8 characters"
          className="pl-9"
          error={errors.password?.message}
          {...register("password")}
        />
      </div>
      <div className="relative">
        <Lock className="pointer-events-none absolute left-3 top-[42px] h-4 w-4 text-[var(--muted-foreground)]" />
        <TextField
          label="Confirm password"
          type="password"
          autoComplete="new-password"
          placeholder="Repeat your password"
          className="pl-9"
          error={errors.confirmPassword?.message}
          {...register("confirmPassword")}
        />
      </div>
      <Button type="submit" className="w-full" loading={submitting}>
        Create account
      </Button>
      <p className="text-center text-xs text-[var(--muted-foreground)]">
        Registration is rate-limited by the API.
      </p>
      <p className="text-center text-sm text-[var(--muted-foreground)]">
        Already have an account?{" "}
        <Link className="font-medium text-[var(--accent)] hover:underline" href="/login">
          Sign in
        </Link>
      </p>
    </form>
  );
}
