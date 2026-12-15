import { useState } from "react";
import { signup, loginWithPassword, ApiError } from "../lib/api";

interface Props {
  onLoggedIn: (token: string) => void;
}

type Mode = "signin" | "signup";

export default function Login({ onLoggedIn }: Props) {
  const [mode, setMode] = useState<Mode>("signin");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [companyName, setCompanyName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [showPassword, setShowPassword] = useState(false);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      if (mode === "signin") {
        const token = await loginWithPassword(email, password);
        onLoggedIn(token);
      } else {
        const token = await signup({
          email,
          password,
          display_name: displayName,
          company_name: companyName,
        });
        onLoggedIn(token);
      }
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Something went wrong. Please try again.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div style={styles.page}>
      <div style={styles.backgroundGlow} />
      <div style={styles.waveOne} />
      <div style={styles.waveTwo} />

      <div style={styles.content}>
        <section style={styles.brandArea}>
          <div style={styles.partnerRow}>
            <div style={styles.fulcrum}>FULCRUM<br />DIGITAL</div>
            <div style={styles.divider} />
            <div style={styles.fdBox}>FD</div>
            <div style={styles.databricksMark}>
              <span style={styles.dbLayer} />
              <span style={styles.dbLayer} />
              <span style={styles.dbLayer} />
            </div>
            <div style={styles.databricksText}>Databricks</div>
          </div>

          <div style={styles.productLockup}>
            <div style={styles.infinityMark}>∞</div>
            <div style={styles.productName}>ANALYTIX<span>STUDIO</span></div>
          </div>

          <div style={styles.edition}>FULCRUM DIGITAL · DATABRICKS EDITION</div>
        </section>

        <section style={styles.card}>
          <h1 style={styles.title}>{mode === "signin" ? "Sign in to your account" : "Create your account"}</h1>
          <p style={styles.subtitle}>
            {mode === "signin"
              ? "Enter your credentials to access Analytix Studio"
              : "Set up your Analytix Studio workspace"}
          </p>

          <div style={styles.tabs}>
            <button
              type="button"
              style={mode === "signin" ? styles.tabActive : styles.tab}
              onClick={() => { setMode("signin"); setError(null); }}
            >
              Sign in
            </button>
            <button
              type="button"
              style={mode === "signup" ? styles.tabActive : styles.tab}
              onClick={() => { setMode("signup"); setError(null); }}
            >
              Create account
            </button>
          </div>

          <form onSubmit={handleSubmit}>
            {mode === "signup" && (
              <>
                <label style={styles.label}>Name</label>
                <input
                  style={styles.input}
                  placeholder="Your name"
                  value={displayName}
                  onChange={(e) => setDisplayName(e.target.value)}
                  required
                />
                <label style={styles.label}>Company</label>
                <input
                  style={styles.input}
                  placeholder="Company name"
                  value={companyName}
                  onChange={(e) => setCompanyName(e.target.value)}
                  required
                />
              </>
            )}

            <label style={styles.label}>Email address</label>
            <div style={styles.inputWrap}>
              <span style={styles.inputIcon}>⌾</span>
              <input
                style={styles.inputWithIcon}
                type="email"
                placeholder="Email address"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                required
                autoComplete="username"
              />
            </div>

            <label style={styles.label}>Password</label>
            <div style={styles.inputWrap}>
              <span style={styles.inputIcon}>▣</span>
              <input
                style={styles.inputWithIcon}
                type={showPassword ? "text" : "password"}
                placeholder="Password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
                minLength={mode === "signup" ? 8 : undefined}
                autoComplete={mode === "signin" ? "current-password" : "new-password"}
              />
              <button type="button" style={styles.eyeButton} onClick={() => setShowPassword((v) => !v)} aria-label="Show password">
                {showPassword ? "◉" : "◌"}
              </button>
            </div>

            {error && <div style={styles.error}>{error}</div>}

            <button type="submit" style={styles.loginButton} disabled={loading}>
              {loading ? "Please wait…" : mode === "signin" ? "Login  →" : "Create account  →"}
            </button>
          </form>

          {mode === "signin" && <button type="button" style={styles.forgot}>Forgot password?</button>}
        </section>
      </div>
    </div>
  );
}

const styles: Record<string, React.CSSProperties> = {
  page: {
    minHeight: "100vh",
    position: "relative",
    overflow: "hidden",
    background: "#020b20",
    color: "#fff",
    fontFamily: "Inter, system-ui, sans-serif",
  },
  backgroundGlow: {
    position: "absolute", inset: 0,
    background: "radial-gradient(circle at 88% 7%, rgba(48,58,255,.48), transparent 34%), radial-gradient(circle at 62% 54%, rgba(12,74,180,.22), transparent 35%)",
  },
  waveOne: {
    position: "absolute", left: "-8%", right: "-8%", bottom: "-8%", height: "38%",
    opacity: .72,
    background: "radial-gradient(ellipse at 25% 70%, transparent 0 42%, rgba(31,84,255,.32) 43% 44%, transparent 45%), radial-gradient(ellipse at 60% 50%, transparent 0 45%, rgba(31,84,255,.26) 46% 47%, transparent 48%)",
    transform: "rotate(-4deg)",
  },
  waveTwo: {
    position: "absolute", left: "-5%", right: "-5%", bottom: "-2%", height: "25%",
    borderTop: "1px solid rgba(32,99,255,.18)",
    boxShadow: "0 -25px 80px rgba(24,71,255,.12)",
    transform: "skewY(-5deg)",
  },
  content: {
    position: "relative", zIndex: 2, minHeight: "100vh", width: "min(1320px, 92vw)", margin: "0 auto",
    display: "grid", gridTemplateColumns: "1fr 500px", gap: 70, alignItems: "center", padding: "40px 0",
    boxSizing: "border-box",
  },
  brandArea: { paddingLeft: 18 },
  partnerRow: { display: "flex", alignItems: "center", gap: 16, marginBottom: 72 },
  fulcrum: { fontSize: 18, lineHeight: 1.05, fontWeight: 800, letterSpacing: .2 },
  divider: { width: 1, height: 34, background: "rgba(255,255,255,.45)" },
  fdBox: { width: 32, height: 24, display: "grid", placeItems: "center", background: "#fff", color: "#071227", fontWeight: 800, fontSize: 14 },
  databricksMark: { position: "relative", width: 42, height: 42, marginLeft: 10 },
  dbLayer: { position: "absolute", left: 5, width: 29, height: 29, border: "4px solid #ff3621", transform: "rotate(30deg) skewX(-7deg)", boxSizing: "border-box" },
  databricksText: { fontSize: 26, fontWeight: 700, letterSpacing: -.5 },
  productLockup: { display: "flex", alignItems: "center", gap: 18 },
  infinityMark: { fontSize: 67, lineHeight: .8, fontWeight: 700, transform: "rotate(-2deg)" },
  productName: { fontSize: 50, fontWeight: 800, letterSpacing: -2.5 },
  edition: { marginTop: 34, fontSize: 20, letterSpacing: 2.5, color: "#a15cff", fontWeight: 800 },
  card: {
    width: "100%", boxSizing: "border-box", padding: "52px 50px 42px", borderRadius: 12,
    border: "1px solid rgba(55,117,255,.55)", background: "rgba(3,18,49,.82)",
    boxShadow: "0 20px 80px rgba(0,0,0,.28)", backdropFilter: "blur(12px)",
  },
  title: { margin: 0, fontSize: 29, letterSpacing: -.7 },
  subtitle: { margin: "12px 0 28px", color: "#9db3df", fontSize: 16 },
  tabs: { display: "flex", gap: 4, marginBottom: 25, borderBottom: "1px solid rgba(73,112,182,.25)" },
  tab: { flex: 1, padding: "11px 8px", background: "transparent", border: 0, color: "#8197c3", cursor: "pointer", fontWeight: 700 },
  tabActive: { flex: 1, padding: "11px 8px", background: "transparent", border: 0, borderBottom: "2px solid #2871ff", color: "#fff", cursor: "pointer", fontWeight: 800 },
  label: { display: "block", fontSize: 12, color: "#9db3df", margin: "0 0 7px" },
  inputWrap: { position: "relative", marginBottom: 20 },
  inputIcon: { position: "absolute", left: 20, top: "50%", transform: "translateY(-50%)", color: "#9ab4ec", fontSize: 23, zIndex: 1 },
  input: { width: "100%", height: 52, boxSizing: "border-box", padding: "0 16px", marginBottom: 20, borderRadius: 9, border: "1px solid #3274ff", background: "rgba(4,22,58,.62)", color: "#fff", outline: "none", fontSize: 15 },
  inputWithIcon: { width: "100%", height: 52, boxSizing: "border-box", padding: "0 48px 0 78px", borderRadius: 9, border: "1px solid #3274ff", background: "rgba(4,22,58,.62)", color: "#fff", outline: "none", fontSize: 15 },
  eyeButton: { position: "absolute", right: 16, top: "50%", transform: "translateY(-50%)", background: "none", border: 0, color: "#8fa9de", cursor: "pointer", fontSize: 22 },
  error: { margin: "-4px 0 14px", padding: "10px 12px", borderRadius: 8, color: "#ffb6b6", background: "rgba(160,35,45,.18)", border: "1px solid rgba(255,100,100,.3)", fontSize: 13 },
  loginButton: { width: "100%", height: 60, border: 0, borderRadius: 9, background: "linear-gradient(90deg,#286cff,#2461ed)", color: "#fff", fontSize: 17, fontWeight: 800, cursor: "pointer", boxShadow: "0 8px 28px rgba(27,91,255,.25)" },
  forgot: { display: "block", margin: "30px auto 0", border: 0, background: "transparent", color: "#9db3df", cursor: "pointer", fontSize: 14 },
};
