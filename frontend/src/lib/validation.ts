export const LIMITS = {
  name: 100,
  company: 120,
  email: 254,
  password: 128,
  host: 255,
  id: 255,
  catalog: 128,
  schema: 128,
  secret: 512,
  title: 120,
  description: 500,
  question: 2000,
};

export function required(value: string, label: string): string | null {
  return value.trim() ? null : `${label} is required.`;
}

export function minLength(value: string, min: number, label: string): string | null {
  return value.trim().length >= min
    ? null
    : `${label} must be at least ${min} characters.`;
}

export function maxLength(value: string, max: number, label: string): string | null {
  return value.trim().length <= max
    ? null
    : `${label} must be ${max} characters or fewer.`;
}

export function companyName(value: string): string | null {
  const v = value.trim().replace(/\s+/g, " ");

  if (!v) return "Company name is required.";
  if (v.length < 2) return "Company name must be at least 2 characters.";
  if (v.length > LIMITS.company) {
    return `Company name must be ${LIMITS.company} characters or fewer.`;
  }
  if (!/[A-Za-z]/.test(v)) {
    return "Company name must contain at least one letter.";
  }

  // Allow normal legal/business-name punctuation:
  // Mahindra & Mahindra, ABC-Infra, J.P. Morgan, O'Brien Group, ABC (India)
  // Reject SQL/HTML/path-oriented characters such as %, =, <, >, /, \, ;.
  if (!/^[A-Za-z0-9][A-Za-z0-9 &.'()-]*$/.test(v)) {
    return "Company name may contain only letters, numbers, spaces, &, dot, apostrophe, parentheses and hyphen.";
  }

  return null;
}

export function email(value: string): string | null {
  const v = value.trim();

  if (!v) return "Email is required.";
  if (v.length > LIMITS.email) {
    return `Email must be ${LIMITS.email} characters or fewer.`;
  }

  return /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(v)
    ? null
    : "Enter a valid email address.";
}

export function password(
  value: string,
  requiredValue = true,
): string | null {
  if (!value && !requiredValue) return null;
  if (!value) return "Password is required.";
  if (value.length < 8) return "Password must be at least 8 characters.";
  if (value.length > LIMITS.password) {
    return `Password must be ${LIMITS.password} characters or fewer.`;
  }

  return null;
}

export function databricksHost(value: string): string | null {
  const v = value.trim();

  if (!v) return "Databricks workspace host is required.";
  if (v.length > LIMITS.host) {
    return `Workspace host must be ${LIMITS.host} characters or fewer.`;
  }
  if (/^https?:\/\//i.test(v)) {
    return "Enter the Databricks host without http:// or https://.";
  }
  if (!/^[a-z0-9.-]+$/i.test(v) || !v.includes(".")) {
    return "Enter a valid Databricks workspace host.";
  }

  return null;
}

export function simpleIdentifier(
  value: string,
  label: string,
  requiredValue = true,
): string | null {
  const v = value.trim();

  if (!v) return requiredValue ? `${label} is required.` : null;
  if (v.length > LIMITS.id) return `${label} is too long.`;

  return /^[A-Za-z0-9_.-]+$/.test(v)
    ? null
    : `${label} may contain only letters, numbers, dot, underscore and hyphen.`;
}

export function firstError(
  ...errors: Array<string | null | undefined>
): string | null {
  return errors.find(Boolean) ?? null;
}
