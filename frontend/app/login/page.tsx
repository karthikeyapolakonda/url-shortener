import Link from "next/link";

import { LoginForm } from "@/components/auth/LoginForm";
import { AuthShell } from "@/components/layout/AuthShell";

export const metadata = {
  title: "Login",
};

export default function LoginPage() {
  return (
    <AuthShell
      title="Sign in"
      subtitle="Use your backend account to manage account-scoped short links."
      subtitle="Demo email: demoaccount@gmail.com"
      subtitle="Password: DemoUrl"
      footer={
        <>
          Need an account?{" "}
          <Link className="font-medium text-[var(--accent)] hover:underline" href="/register">
            Register
          </Link>
        </>
      }
    >
      <LoginForm />
    </AuthShell>
  );
}
