import { useEffect, useMemo, useState } from "react";
import type { FormEvent, JSX, MouseEvent } from "react";

import { appInfo } from "../../appInfo.ts";
import { ArrowLeftIcon } from "../../components/Icons.tsx";
import { buildLoginUrl } from "../../lib/api/auth.ts";
import {
  DEFAULT_HANDWRITING_SLUG,
  DEFAULT_INK_STYLE_SLUG,
  DEFAULT_PAPER_TEXTURE_SLUG,
  ProfileApiError,
  profileApi,
} from "../../lib/api/profile.ts";
import type {
  ReaderProfile,
  StyleCatalog,
  StyleOption,
  UpdateProfileInput,
} from "../../lib/api/profile.ts";
import { buildLibraryPath, buildProfilePath } from "../../lib/routing.ts";
import { AuthControls } from "../auth/AuthControls.tsx";
import type { AuthState } from "../auth/useAuth.ts";

interface ProfileViewProps {
  readonly auth: AuthState;
  readonly onNavigate: (path: string) => void;
}

type LoadState =
  | { readonly kind: "loading" }
  | { readonly kind: "error"; readonly message: string }
  | {
      readonly kind: "ready";
      readonly catalog: StyleCatalog;
      readonly profile: ReaderProfile;
    };

function resolveSelectedId(
  selected: StyleOption | null,
  options: readonly StyleOption[],
  defaultSlug: string,
): string | null {
  if (selected) {
    return selected.id;
  }
  const fallback = options.find((item) => item.slug === defaultSlug);
  return fallback ? fallback.id : null;
}

function findSlugById(
  id: string | null,
  options: readonly StyleOption[],
  fallbackSlug: string,
): string {
  if (!id) {
    return fallbackSlug;
  }
  return options.find((item) => item.id === id)?.slug ?? fallbackSlug;
}

export function ProfileView({ auth, onNavigate }: ProfileViewProps): JSX.Element {
  const [loadState, setLoadState] = useState<LoadState>({ kind: "loading" });
  const [retryToken, setRetryToken] = useState(0);

  const [displayName, setDisplayName] = useState("");
  const [username, setUsername] = useState("");
  const [handwritingFontId, setHandwritingFontId] = useState<string | null>(null);
  const [inkStyleId, setInkStyleId] = useState<string | null>(null);
  const [paperTextureId, setPaperTextureId] = useState<string | null>(null);

  const [isSaving, setIsSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saveMessage, setSaveMessage] = useState<string | null>(null);

  useEffect(() => {
    document.title = `Reader Identity — ${appInfo.name}`;
  }, []);

  useEffect(() => {
    if (auth.status !== "authenticated") {
      return;
    }

    const controller = new AbortController();

    async function load(): Promise<void> {
      setLoadState({ kind: "loading" });
      try {
        const [catalog, profile] = await Promise.all([
          profileApi.getStyles({ bypassCache: retryToken > 0, signal: controller.signal }),
          profileApi.getMyProfile({ signal: controller.signal }),
        ]);
        if (controller.signal.aborted) {
          return;
        }
        setDisplayName(profile.display_name);
        setUsername(profile.username);
        setHandwritingFontId(
          resolveSelectedId(
            profile.handwriting_font,
            catalog.handwriting_fonts,
            DEFAULT_HANDWRITING_SLUG,
          ),
        );
        setInkStyleId(
          resolveSelectedId(profile.ink_style, catalog.ink_styles, DEFAULT_INK_STYLE_SLUG),
        );
        setPaperTextureId(
          resolveSelectedId(
            profile.paper_texture,
            catalog.paper_textures,
            DEFAULT_PAPER_TEXTURE_SLUG,
          ),
        );
        setLoadState({ kind: "ready", catalog, profile });
      } catch (error: unknown) {
        if (controller.signal.aborted) {
          return;
        }
        const message =
          error instanceof ProfileApiError
            ? error.message
            : "Unable to load your reader identity right now.";
        setLoadState({ kind: "error", message });
      }
    }

    void load();
    return () => controller.abort();
  }, [auth.status, retryToken]);

  const isDirty = useMemo(() => {
    if (loadState.kind !== "ready") {
      return false;
    }
    const { profile, catalog } = loadState;
    const currentFont = resolveSelectedId(
      profile.handwriting_font,
      catalog.handwriting_fonts,
      DEFAULT_HANDWRITING_SLUG,
    );
    const currentInk = resolveSelectedId(
      profile.ink_style,
      catalog.ink_styles,
      DEFAULT_INK_STYLE_SLUG,
    );
    const currentPaper = resolveSelectedId(
      profile.paper_texture,
      catalog.paper_textures,
      DEFAULT_PAPER_TEXTURE_SLUG,
    );

    return (
      displayName.trim() !== profile.display_name ||
      username.trim().toLowerCase() !== profile.username ||
      handwritingFontId !== currentFont ||
      inkStyleId !== currentInk ||
      paperTextureId !== currentPaper
    );
  }, [displayName, handwritingFontId, inkStyleId, loadState, paperTextureId, username]);

  function handleLibraryClick(event: MouseEvent<HTMLAnchorElement>): void {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) {
      return;
    }
    event.preventDefault();
    onNavigate(buildLibraryPath());
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    if (loadState.kind !== "ready" || !auth.user || isSaving) {
      return;
    }

    const { profile, catalog } = loadState;
    const payload: UpdateProfileInput = {};
    const trimmedName = displayName.trim();
    const normalizedUser = username.trim().toLowerCase();

    const currentFont = resolveSelectedId(
      profile.handwriting_font,
      catalog.handwriting_fonts,
      DEFAULT_HANDWRITING_SLUG,
    );
    const currentInk = resolveSelectedId(
      profile.ink_style,
      catalog.ink_styles,
      DEFAULT_INK_STYLE_SLUG,
    );
    const currentPaper = resolveSelectedId(
      profile.paper_texture,
      catalog.paper_textures,
      DEFAULT_PAPER_TEXTURE_SLUG,
    );

    const nextPayload: {
      username?: string;
      display_name?: string;
      handwriting_font_id?: string | null;
      ink_style_id?: string | null;
      paper_texture_id?: string | null;
    } = { ...payload };

    if (trimmedName !== profile.display_name) {
      nextPayload.display_name = trimmedName;
    }
    if (normalizedUser !== profile.username) {
      nextPayload.username = normalizedUser;
    }
    if (handwritingFontId !== currentFont) {
      nextPayload.handwriting_font_id = handwritingFontId;
    }
    if (inkStyleId !== currentInk) {
      nextPayload.ink_style_id = inkStyleId;
    }
    if (paperTextureId !== currentPaper) {
      nextPayload.paper_texture_id = paperTextureId;
    }

    if (Object.keys(nextPayload).length === 0) {
      return;
    }

    setIsSaving(true);
    setSaveError(null);
    setSaveMessage(null);

    try {
      const updated = await profileApi.updateMyProfile(nextPayload, auth.user.csrf_token);
      auth.applyUpdatedProfile(updated);
      setDisplayName(updated.display_name);
      setUsername(updated.username);
      setHandwritingFontId(
        resolveSelectedId(
          updated.handwriting_font,
          catalog.handwriting_fonts,
          DEFAULT_HANDWRITING_SLUG,
        ),
      );
      setInkStyleId(
        resolveSelectedId(updated.ink_style, catalog.ink_styles, DEFAULT_INK_STYLE_SLUG),
      );
      setPaperTextureId(
        resolveSelectedId(
          updated.paper_texture,
          catalog.paper_textures,
          DEFAULT_PAPER_TEXTURE_SLUG,
        ),
      );
      setLoadState({ kind: "ready", catalog, profile: updated });
      setSaveMessage("Your reader identity has been updated.");
    } catch (error: unknown) {
      const message =
        error instanceof ProfileApiError
          ? error.message
          : "Unable to save your changes right now.";
      setSaveError(message);
    } finally {
      setIsSaving(false);
    }
  }

  return (
    <div className="profile-room">
      <a href="#profile-content" className="skip-link">
        Skip to profile
      </a>
      <header className="book-topbar">
        <a
          href={buildLibraryPath()}
          className="nav-link book-topbar-start"
          onClick={handleLibraryClick}
        >
          <ArrowLeftIcon />
          <span>Library</span>
        </a>
        <span className="book-topbar-meta">Reader Identity</span>
        <div className="book-topbar-actions">
          <AuthControls
            auth={auth}
            returnTo={buildProfilePath()}
            surface="desk"
            onNavigate={onNavigate}
          />
        </div>
      </header>

      <main id="profile-content" className="profile-main">
        {auth.status === "loading" && (
          <div className="status-sheet" role="status" aria-live="polite">
            <h1>Reader identity</h1>
            <p>Checking your session.</p>
          </div>
        )}

        {auth.status === "anonymous" && (
          <div className="status-sheet">
            <h1>Reader identity</h1>
            <p>
              Sign in to customize your display name, handle, handwriting style, ink, and reading
              paper.
            </p>
            <div className="status-actions">
              <a href={buildLoginUrl(buildProfilePath())} className="editorial-button">
                Sign in
              </a>
              <a
                href={buildLibraryPath()}
                className="ghost-control ghost-control--paper"
                onClick={handleLibraryClick}
              >
                Return to library
              </a>
            </div>
          </div>
        )}

        {auth.status === "authenticated" && loadState.kind === "loading" && (
          <div className="status-sheet" role="status" aria-live="polite">
            <h1>Reader identity</h1>
            <p>Preparing your desk and paper samples.</p>
          </div>
        )}

        {auth.status === "authenticated" && loadState.kind === "error" && (
          <div className="status-sheet" role="alert">
            <h1>Unable to open profile</h1>
            <p>{loadState.message}</p>
            <div className="status-actions">
              <button
                type="button"
                className="editorial-button"
                onClick={() => setRetryToken((count) => count + 1)}
              >
                Retry
              </button>
              <a
                href={buildLibraryPath()}
                className="ghost-control ghost-control--paper"
                onClick={handleLibraryClick}
              >
                Library
              </a>
            </div>
          </div>
        )}

        {auth.status === "authenticated" && loadState.kind === "ready" && (() => {
          const liveHandwriting = findSlugById(
            handwritingFontId,
            loadState.catalog.handwriting_fonts,
            DEFAULT_HANDWRITING_SLUG,
          );
          const liveInk = findSlugById(
            inkStyleId,
            loadState.catalog.ink_styles,
            DEFAULT_INK_STYLE_SLUG,
          );
          const livePaper = findSlugById(
            paperTextureId,
            loadState.catalog.paper_textures,
            DEFAULT_PAPER_TEXTURE_SLUG,
          );
          const liveName = displayName.trim() || loadState.profile.display_name;
          const liveHandle = username.trim() || loadState.profile.username;
          const initials = liveName
            .split(/\s+/)
            .filter(Boolean)
            .slice(0, 2)
            .map((part) => part[0]?.toUpperCase() ?? "")
            .join("") || "UL";

          return (
            <div className="studio-layout">
              <section className="profile-sheet" aria-labelledby="profile-heading">
                <header className="profile-sheet-header">
                  <h1 id="profile-heading" className="profile-title">
                    Reader Identity
                  </h1>
                  <p className="profile-subtitle">
                    Tailor your literary hand, historical ink, and reading paper. Every note you
                    leave in the margin carries your chosen imprint.
                  </p>
                </header>

                <form
                  className="profile-form"
                  onSubmit={(event) => void handleSubmit(event)}
                  noValidate
                >
                  <div className="profile-fields-grid">
                    <div className="profile-field">
                      <label htmlFor="profile-display-name" className="profile-label">
                        Display name
                      </label>
                      <input
                        id="profile-display-name"
                        name="display_name"
                        type="text"
                        className="profile-input"
                        value={displayName}
                        onChange={(event) => {
                          setDisplayName(event.target.value);
                          setSaveMessage(null);
                        }}
                        maxLength={80}
                        autoComplete="name"
                        aria-describedby="display-name-hint"
                      />
                      <p id="display-name-hint" className="profile-hint">
                        Shown beside your notes in the margin (1–80 plain-text characters).
                      </p>
                    </div>

                    <div className="profile-field">
                      <label htmlFor="profile-username" className="profile-label">
                        Username
                      </label>
                      <input
                        id="profile-username"
                        name="username"
                        type="text"
                        className="profile-input"
                        value={username}
                        onChange={(event) => {
                          setUsername(event.target.value);
                          setSaveMessage(null);
                        }}
                        maxLength={32}
                        autoComplete="username"
                        aria-describedby="username-hint"
                      />
                      <p id="username-hint" className="profile-hint">
                        3–32 lowercase letters, digits, underscores, or hyphens.
                      </p>
                    </div>
                  </div>

                  <fieldset className="style-fieldset">
                    <legend className="style-legend">Handwriting style</legend>
                    <div className="style-option-grid">
                      {loadState.catalog.handwriting_fonts.map((font) => {
                        const checked = handwritingFontId === font.id;
                        return (
                          <label
                            key={font.id}
                            className={`style-card${checked ? " style-card--selected" : ""}`}
                          >
                            <input
                              type="radio"
                              name="handwriting_font"
                              className="visually-hidden"
                              checked={checked}
                              onChange={() => {
                                setHandwritingFontId(font.id);
                                setSaveMessage(null);
                              }}
                            />
                            <span
                              className="style-card-sample"
                              data-handwriting-font={font.slug}
                            >
                              A quiet note in the margin
                            </span>
                            <span className="style-card-name">
                              {font.display_name}
                              {font.slug === DEFAULT_HANDWRITING_SLUG ? " · Default" : ""}
                            </span>
                          </label>
                        );
                      })}
                    </div>
                  </fieldset>

                  <fieldset className="style-fieldset">
                    <legend className="style-legend">Historical ink</legend>
                    <div className="style-option-grid style-option-grid--compact">
                      {loadState.catalog.ink_styles.map((ink) => {
                        const checked = inkStyleId === ink.id;
                        return (
                          <label
                            key={ink.id}
                            className={`style-card style-card--ink${checked ? " style-card--selected" : ""}`}
                          >
                            <input
                              type="radio"
                              name="ink_style"
                              className="visually-hidden"
                              checked={checked}
                              onChange={() => {
                                setInkStyleId(ink.id);
                                setSaveMessage(null);
                              }}
                            />
                            <span
                              className="ink-swatch"
                              data-ink-style={ink.slug}
                              aria-hidden="true"
                            />
                            <span className="style-card-name">
                              {ink.display_name}
                              {ink.slug === DEFAULT_INK_STYLE_SLUG ? " · Default" : ""}
                            </span>
                          </label>
                        );
                      })}
                    </div>
                  </fieldset>

                  <fieldset className="style-fieldset">
                    <legend className="style-legend">Reading paper</legend>
                    <div className="style-option-grid">
                      {loadState.catalog.paper_textures.map((paper) => {
                        const checked = paperTextureId === paper.id;
                        return (
                          <label
                            key={paper.id}
                            className={`style-card style-card--paper${checked ? " style-card--selected" : ""}`}
                          >
                            <input
                              type="radio"
                              name="paper_texture"
                              className="visually-hidden"
                              checked={checked}
                              onChange={() => {
                                setPaperTextureId(paper.id);
                                setSaveMessage(null);
                              }}
                            />
                            <span
                              className="paper-swatch"
                              data-paper-texture={paper.slug}
                              aria-hidden="true"
                            >
                              Aa
                            </span>
                            <span className="style-card-name">
                              {paper.display_name}
                              {paper.slug === DEFAULT_PAPER_TEXTURE_SLUG ? " · Default" : ""}
                            </span>
                          </label>
                        );
                      })}
                    </div>
                  </fieldset>

                  {saveError && (
                    <p className="profile-feedback profile-feedback--error" role="alert">
                      {saveError}
                    </p>
                  )}

                  {saveMessage && (
                    <p
                      className="profile-feedback profile-feedback--success"
                      role="status"
                      aria-live="polite"
                    >
                      {saveMessage}
                    </p>
                  )}

                  <div className="profile-actions">
                    <button
                      type="submit"
                      className="editorial-button"
                      disabled={!isDirty || isSaving}
                    >
                      {isSaving ? "Saving…" : "Save reader identity"}
                    </button>
                    <a
                      href={buildLibraryPath()}
                      className="nav-link nav-link--paper"
                      onClick={handleLibraryClick}
                    >
                      Return to library
                    </a>
                  </div>
                </form>
              </section>

              <aside className="studio-preview-rail" aria-label="Live bookplate and margin preview">
                <div className="bookplate-card" data-paper-texture={livePaper}>
                  <div className="bookplate-frame">
                    <span className="bookplate-crest" data-ink-style={liveInk} aria-hidden="true">
                      {initials}
                    </span>
                    <span className="bookplate-motto">Ex Libris · Usher Library</span>
                    <p className="bookplate-name">{liveName}</p>
                    <p className="bookplate-handle">@{liveHandle}</p>
                  </div>
                </div>

                <div className="studio-page-preview" data-paper-texture={livePaper}>
                  <p className="studio-page-running">The Fall of the House of Usher</p>
                  <div className="studio-page-grid">
                    <div className="studio-page-margin">
                      <p
                        className="marginalia-preview-note"
                        data-handwriting-font={liveHandwriting}
                        data-ink-style={liveInk}
                      >
                        &ldquo;An atmosphere of sorrow hangs over the very stones of the
                        house.&rdquo;
                      </p>
                      <p className="marginalia-preview-signature">— {liveName}</p>
                    </div>
                    <div className="studio-page-text">
                      <p className="marginalia-preview-booktext">
                        During the whole of a{" "}
                        <mark className="passage-mark" data-density="1" data-ink-mark={liveInk}>
                          dull, dark, and soundless day
                        </mark>{" "}
                        in the autumn of the year, when the clouds hung oppressively low in the
                        heavens…
                      </p>
                    </div>
                  </div>
                </div>
              </aside>
            </div>
          );
        })()}
      </main>
    </div>
  );
}
