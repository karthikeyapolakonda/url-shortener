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
import { loginSchema, type LoginInput } from "@/lib/validation";

export function LoginForm() {
  const { login } = useAuth();
  const [submitting, setSubmitting] = useState(false);
  const {
    register,
    handleSubmit,
    formState: { errors },
  } = useForm<LoginInput>({
    resolver: zodResolver(loginSchema),
    defaultValues: { email: "", password: "" },
  });

  const onSubmit = handleSubmit(async (values) => {
    setSubmitting(true);
    try {
      await login(values);
    } catch (error) {
      toast.error(error instanceof ApiError ? error.message : "Could not sign in.");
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
          autoComplete="current-password"
          placeholder="At least 8 characters"
          className="pl-9"
          error={errors.password?.message}
          {...register("password")}
        />
      </div>
      <Button type="submit" className="w-full" loading={submitting}>
        Sign in
      </Button>
      <p className="text-center text-xs text-[var(--muted-foreground)]">
        Login attempts are rate-limited by the API.
      </p>
      <p className="text-center text-sm text-[var(--muted-foreground)]">
        New here?{" "}
        <Link className="font-medium text-[var(--accent)] hover:underline" href="/register">
          Create an account
        </Link>
      </p>
    </form>
  );
}
