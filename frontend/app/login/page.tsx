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
      subtitle="Use your backend account to manage account-scoped short links. Demo email: demoaccount@gmail.com Password: Demo1234"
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
