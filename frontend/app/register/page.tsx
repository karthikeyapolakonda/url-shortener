import Link from "next/link";

import { RegisterForm } from "@/components/auth/RegisterForm";
import { AuthShell } from "@/components/layout/AuthShell";

export const metadata = {
  title: "Register",
};

export default function RegisterPage() {
  return (
    <AuthShell
      title="Create account"
      subtitle="Register once, then the backend returns a JWT and your current user profile."
      footer={
        <>
          Already registered?{" "}
          <Link className="font-medium text-[var(--accent)] hover:underline" href="/login">
            Sign in
          </Link>
        </>
      }
    >
      <RegisterForm />
    </AuthShell>
  );
}
