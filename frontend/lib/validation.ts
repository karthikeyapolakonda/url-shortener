import { z } from "zod";

const aliasPattern = /^[a-zA-Z0-9_-]+$/;
const emptyToUndefined = (value: unknown) =>
  typeof value === "string" && value.trim() === "" ? undefined : value;

export const loginSchema = z.object({
  email: z.string().trim().email("Enter a valid email address."),
  password: z.string().min(8, "Password must be at least 8 characters.").max(128),
});

export const registerSchema = loginSchema
  .extend({
    confirmPassword: z.string().min(8, "Confirm your password."),
  })
  .refine((values) => values.password === values.confirmPassword, {
    message: "Passwords do not match.",
    path: ["confirmPassword"],
  });

export const createLinkSchema = z.object({
  url: z
    .string()
    .trim()
    .min(1, "Paste a URL to shorten.")
    .url("Enter a valid URL.")
    .refine((value) => /^https?:\/\//i.test(value), "Use an HTTP or HTTPS URL."),
  custom_code: z.preprocess(
    emptyToUndefined,
    z
      .string()
      .trim()
      .min(3, "Alias must be at least 3 characters.")
      .max(32, "Alias must be 32 characters or fewer.")
      .regex(aliasPattern, "Use only letters, numbers, hyphens, and underscores.")
      .optional(),
  ),
  expires_in_days: z.preprocess(
    emptyToUndefined,
    z.coerce
      .number()
      .int("Expiration must be a whole number of days.")
      .min(1, "Expiration must be at least 1 day.")
      .max(3650, "Expiration can be no more than 3650 days.")
      .optional(),
  ),
});

export type LoginInput = z.infer<typeof loginSchema>;
export type RegisterInput = z.infer<typeof registerSchema>;
export type CreateLinkFormInput = z.input<typeof createLinkSchema>;
export type CreateLinkPayload = z.output<typeof createLinkSchema>;
