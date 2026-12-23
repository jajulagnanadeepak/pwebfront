/** Form rules. The API checks everything again; these exist to give faster feedback. */
import { z } from "zod"

const password = z
  .string()
  .min(10, "Use at least 10 characters.")
  .max(128, "Use at most 128 characters.")
const email = z.email("Enter a valid email address.")
const fullName = z.string().trim().min(1, "Enter your name.").max(100, "Use a shorter name.")
const relativePath = z
  .string()
  .trim()
  .min(1, "Enter a path. Use . for the top folder.")
  .refine((value) => !value.startsWith("/") && !value.split("/").includes(".."), {
    error: "Enter a path inside the repository, such as apps/web.",
  })

export const loginSchema = z.object({ email, password: z.string().min(1, "Enter your password.") })
export const signUpSchema = z.object({ full_name: fullName, email, password })
export const profileSchema = z.object({ full_name: fullName })
export const passwordSchema = z
  .object({
    current_password: z.string().min(1, "Enter your current password."),
    new_password: password,
    confirm_password: z.string(),
  })
  .refine((data) => data.new_password === data.confirm_password, {
    error: "The passwords do not match.",
    path: ["confirm_password"],
  })

export const repositorySchema = z.object({
  url: z
    .string()
    .trim()
    .regex(/^https:\/\/[^\s@/]+(\/[^\s/?#]+){2,}\/?$/, {
      error: "Enter an HTTPS repository URL, such as https://github.com/you/app.",
    }),
  default_branch: z.string().trim().min(1, "Enter a branch, such as main."),
  root_directory: relativePath,
})

const projectFields = z.object({
  name: z.string().trim().min(2, "Use at least 2 characters.").max(80, "Use a shorter name."),
  framework: z.string().min(1, "Choose a framework."),
  install_command: z.string().trim().max(500, "Use a shorter command."),
  build_command: z.string().trim().max(500, "Use a shorter command."),
  // Empty means "detect it" when the framework is detected automatically.
  output_directory: z.string().trim(),
  node_version: z.enum(["auto", "22", "24", "26"]),
})

function checkOutput(
  data: { framework: string; output_directory: string },
  context: z.RefinementCtx,
) {
  if (!data.output_directory) {
    if (data.framework !== "auto") {
      context.addIssue({
        code: "custom",
        path: ["output_directory"],
        message: "Enter the output folder, or choose Detect automatically.",
      })
    }
    return
  }
  const result = relativePath.safeParse(data.output_directory)
  if (!result.success) {
    context.addIssue({
      code: "custom",
      path: ["output_directory"],
      message: result.error.issues[0]!.message,
    })
  }
}

export const projectSchema = projectFields.superRefine(checkOutput)

export const newProjectSchema = projectFields
  .extend({ repository: repositorySchema })
  .superRefine(checkOutput)

export const variableSchema = z.object({
  key: z
    .string()
    .trim()
    .max(128, "Use a shorter name.")
    .regex(/^[A-Za-z_][A-Za-z0-9_]*$/, {
      error: "Use letters, digits and underscores, and do not start with a digit.",
    }),
  value: z.string().max(32_768, "This value is too long."),
  environment: z.enum(["production", "preview"]),
})

export const domainSchema = z.object({
  hostname: z
    .string()
    .trim()
    .regex(/^[^\s/:@]+\.[^\s/:@.]+$/, { error: "Enter a domain only, such as www.example.com." }),
})

export type LoginForm = z.infer<typeof loginSchema>
export type SignUpForm = z.infer<typeof signUpSchema>
export type ProfileForm = z.infer<typeof profileSchema>
export type PasswordForm = z.infer<typeof passwordSchema>
export type RepositoryForm = z.infer<typeof repositorySchema>
export type ProjectForm = z.infer<typeof projectSchema>
export type NewProjectForm = z.infer<typeof newProjectSchema>
export type VariableForm = z.infer<typeof variableSchema>
export type DomainForm = z.infer<typeof domainSchema>

/** One DNS label, as the API checks it: the project's address is <subdomain>.<sites domain>. */
export const subdomainSchema = z.object({
  subdomain: z
    .string()
    .trim()
    .toLowerCase()
    .regex(
      /^[a-z0-9](?:[a-z0-9-]{0,48}[a-z0-9])?$/,
      "Use 1 to 50 lowercase letters, digits and hyphens, starting and ending with a letter or digit.",
    )
    .refine(
      (value) => !value.includes("--"),
      "Two hyphens in a row are kept for deployment addresses.",
    ),
})
export type SubdomainForm = z.infer<typeof subdomainSchema>
