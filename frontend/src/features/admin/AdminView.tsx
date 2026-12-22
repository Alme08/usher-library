import { useCallback, useEffect, useState } from "react";
import type { FormEvent, JSX, MouseEvent } from "react";

import { appInfo } from "../../appInfo.ts";
import { AdminApiError, adminApi } from "../../lib/api/admin.ts";
import type {
  AdminAnnotationItem,
  AdminCommentItem,
  AdminUserItem,
  AuditEventItem,
  CommentStatusFilter,
  UserRoleFilter,
  UserStatusFilter,
} from "../../lib/api/admin.ts";
import { buildLoginUrl } from "../../lib/api/auth.ts";
import { buildAdminPath, buildLibraryPath } from "../../lib/routing.ts";
import { AuthControls } from "../auth/AuthControls.tsx";
import type { AuthState } from "../auth/useAuth.ts";

interface AdminViewProps {
  readonly auth: AuthState;
  readonly onNavigate: (path: string) => void;
}

type AdminTab = "comments" | "annotations" | "users" | "audit";

const PAGE_SIZE = 20;

function formatTimestamp(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return iso;
  }
  return date.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/**
 * Quiet editorial moderation console accessible only to application ADMIN users.
 * Server-side authorization always remains authoritative.
 */
export function AdminView({ auth, onNavigate }: AdminViewProps): JSX.Element {
  const [activeTab, setActiveTab] = useState<AdminTab>("comments");
  const [reason, setReason] = useState("");
  const [offset, setOffset] = useState(0);
  const [total, setTotal] = useState(0);

  const [commentFilter, setCommentFilter] = useState<CommentStatusFilter>("all");
  const [userSearchInput, setUserSearchInput] = useState("");
  const [userSearchQuery, setUserSearchQuery] = useState("");
  const [userStatusFilter, setUserStatusFilter] = useState<UserStatusFilter>("all");
  const [userRoleFilter, setUserRoleFilter] = useState<UserRoleFilter>("all");
  const [auditActionInput, setAuditActionInput] = useState("");
  const [auditActionFilter, setAuditActionFilter] = useState("");

  const [comments, setComments] = useState<readonly AdminCommentItem[]>([]);
  const [annotations, setAnnotations] = useState<readonly AdminAnnotationItem[]>([]);
  const [users, setUsers] = useState<readonly AdminUserItem[]>([]);
  const [auditEvents, setAuditEvents] = useState<readonly AuditEventItem[]>([]);

  const [isLoading, setIsLoading] = useState(false);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [noticeMsg, setNoticeMsg] = useState<string | null>(null);

  useEffect(() => {
    document.title = `Moderation — ${appInfo.name}`;
  }, []);

  const isAdmin = auth.status === "authenticated" && auth.user?.role === "ADMIN";

  const loadActiveTab = useCallback(
    async (signal?: AbortSignal) => {
      if (!isAdmin) return;
      setIsLoading(true);
      setErrorMsg(null);
      try {
        if (activeTab === "comments") {
          const res = await adminApi.listComments({
            status: commentFilter,
            limit: PAGE_SIZE,
            offset,
            signal,
          });
          if (signal?.aborted) return;
          setComments(res.items);
          setTotal(res.total);
        } else if (activeTab === "annotations") {
          const res = await adminApi.listAnnotations({ limit: PAGE_SIZE, offset, signal });
          if (signal?.aborted) return;
          setAnnotations(res.items);
          setTotal(res.total);
        } else if (activeTab === "users") {
          const res = await adminApi.listUsers({
            q: userSearchQuery || undefined,
            status: userStatusFilter,
            role: userRoleFilter,
            limit: PAGE_SIZE,
            offset,
            signal,
          });
          if (signal?.aborted) return;
          setUsers(res.items);
          setTotal(res.total);
        } else {
          const res = await adminApi.listAuditEvents({
            action: auditActionFilter || undefined,
            limit: PAGE_SIZE,
            offset,
            signal,
          });
          if (signal?.aborted) return;
          setAuditEvents(res.items);
          setTotal(res.total);
        }
      } catch (error: unknown) {
        if (signal?.aborted) return;
        setErrorMsg(
          error instanceof AdminApiError ? error.message : "Unable to load moderation data.",
        );
      } finally {
        if (!signal?.aborted) {
          setIsLoading(false);
        }
      }
    },
    [
      activeTab,
      auditActionFilter,
      commentFilter,
      isAdmin,
      offset,
      userRoleFilter,
      userSearchQuery,
      userStatusFilter,
    ],
  );

  useEffect(() => {
    if (!isAdmin) return;
    const controller = new AbortController();
    void loadActiveTab(controller.signal);
    return () => controller.abort();
  }, [isAdmin, loadActiveTab]);

  function handleTabSelect(nextTab: AdminTab): void {
    setActiveTab(nextTab);
    setOffset(0);
    setErrorMsg(null);
    setNoticeMsg(null);
  }

  function handleBackToLibrary(event: MouseEvent<HTMLAnchorElement>): void {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) {
      return;
    }
    event.preventDefault();
    onNavigate(buildLibraryPath());
  }

  async function handleToggleComment(item: AdminCommentItem): Promise<void> {
    if (!auth.user || busyKey) return;
    const nextStatus = item.moderation_status === "visible" ? "hidden" : "visible";
    setBusyKey(`cmt-${item.id}`);
    setErrorMsg(null);
    setNoticeMsg(null);
    try {
      await adminApi.setCommentModeration(item.id, nextStatus, auth.user.csrf_token, reason);
      setReason("");
      setNoticeMsg(nextStatus === "hidden" ? "Comment hidden from readers." : "Comment restored.");
      await loadActiveTab();
    } catch (error: unknown) {
      setErrorMsg(error instanceof AdminApiError ? error.message : "Unable to update comment.");
    } finally {
      setBusyKey(null);
    }
  }

  async function handleDeleteAnnotation(item: AdminAnnotationItem): Promise<void> {
    if (!auth.user || busyKey) return;
    if (!window.confirm(`Remove ${item.author_display_name}'s ${item.kind} on this passage?`)) {
      return;
    }
    setBusyKey(`ann-${item.id}`);
    setErrorMsg(null);
    setNoticeMsg(null);
    try {
      await adminApi.deleteAnnotation(item.id, auth.user.csrf_token, reason);
      setReason("");
      setNoticeMsg("Annotation removed.");
      await loadActiveTab();
    } catch (error: unknown) {
      setErrorMsg(error instanceof AdminApiError ? error.message : "Unable to remove annotation.");
    } finally {
      setBusyKey(null);
    }
  }

  async function handleToggleUserStatus(target: AdminUserItem): Promise<void> {
    if (!auth.user || busyKey) return;
    const nextStatus = target.status === "active" ? "suspended" : "active";
    if (
      nextStatus === "suspended" &&
      !window.confirm(
        `Suspend @${target.username}? Their active sessions will be revoked immediately.`,
      )
    ) {
      return;
    }
    setBusyKey(`status-${target.id}`);
    setErrorMsg(null);
    setNoticeMsg(null);
    try {
      await adminApi.setUserStatus(target.id, nextStatus, auth.user.csrf_token, reason);
      setReason("");
      setNoticeMsg(
        nextStatus === "suspended"
          ? `Suspended @${target.username} and revoked active sessions.`
          : `Reactivated @${target.username}.`,
      );
      await loadActiveTab();
    } catch (error: unknown) {
      setErrorMsg(error instanceof AdminApiError ? error.message : "Unable to update account.");
    } finally {
      setBusyKey(null);
    }
  }

  async function handleToggleUserRole(target: AdminUserItem): Promise<void> {
    if (!auth.user || busyKey) return;
    const nextRole = target.role === "ADMIN" ? "READER" : "ADMIN";
    if (!window.confirm(`Change @${target.username}'s role to ${nextRole}?`)) {
      return;
    }
    setBusyKey(`role-${target.id}`);
    setErrorMsg(null);
    setNoticeMsg(null);
    try {
      await adminApi.setUserRole(target.id, nextRole, auth.user.csrf_token, reason);
      setReason("");
      setNoticeMsg(`Updated @${target.username} to ${nextRole}.`);
      await loadActiveTab();
    } catch (error: unknown) {
      setErrorMsg(error instanceof AdminApiError ? error.message : "Unable to update role.");
    } finally {
      setBusyKey(null);
    }
  }

  function handleUserSearchSubmit(event: FormEvent<HTMLFormElement>): void {
    event.preventDefault();
    setOffset(0);
    setUserSearchQuery(userSearchInput.trim());
  }

  function handleAuditFilterSubmit(event: FormEvent<HTMLFormElement>): void {
    event.preventDefault();
    setOffset(0);
    setAuditActionFilter(auditActionInput.trim());
  }

  if (auth.status === "loading") {
    return (
      <div className="status-panel">
        <div className="status-sheet">
          <h1>Moderation</h1>
          <p>Verifying administrator session…</p>
        </div>
      </div>
    );
  }

  if (auth.status !== "authenticated" || !auth.user) {
    return (
      <div className="status-panel">
        <div className="status-sheet">
          <h1>Administrator access required</h1>
          <p>Sign in with an administrator account to open the moderation desk.</p>
          <div className="status-actions">
            <a href={buildLoginUrl(buildAdminPath())} className="editorial-button">
              Sign in
            </a>
            <a
              href={buildLibraryPath()}
              className="ghost-control ghost-control--paper"
              onClick={handleBackToLibrary}
            >
              Return to library
            </a>
          </div>
        </div>
      </div>
    );
  }

  if (auth.user.role !== "ADMIN") {
    return (
      <div className="status-panel">
        <div className="status-sheet">
          <h1>Restricted area</h1>
          <p>This moderation desk is reserved for library administrators.</p>
          <div className="status-actions">
            <a
              href={buildLibraryPath()}
              className="editorial-button"
              onClick={handleBackToLibrary}
            >
              Return to library
            </a>
          </div>
        </div>
      </div>
    );
  }

  const hasPrev = offset > 0;
  const hasNext = offset + PAGE_SIZE < total;

  return (
    <div className="profile-stage">
      <a href="#admin-content" className="skip-link">
        Skip to moderation desk
      </a>
      <header className="book-topbar">
        <a
          href={buildLibraryPath()}
          className="ghost-control book-topbar-start"
          onClick={handleBackToLibrary}
        >
          Library
        </a>
        <span className="book-topbar-meta">Moderation Desk</span>
        <div className="book-topbar-actions">
          <AuthControls
            auth={auth}
            returnTo={buildAdminPath()}
            surface="desk"
            onNavigate={onNavigate}
          />
        </div>
      </header>

      <main id="admin-content" className="admin-main">
        <section className="admin-sheet" data-paper-texture={auth.paperTextureSlug}>
          <header className="admin-sheet-header">
            <h1 className="admin-title">Moderation Desk</h1>
            <p className="admin-subtitle">
              Quiet stewardship of reader marginalia, accounts, and the append-only audit ledger.
            </p>
          </header>

          <nav className="admin-tabs" aria-label="Moderation sections">
            {(
              [
                ["comments", "Comments"],
                ["annotations", "Annotations"],
                ["users", "Users"],
                ["audit", "Audit Log"],
              ] as const
            ).map(([tabKey, label]) => (
              <button
                key={tabKey}
                type="button"
                className={
                  activeTab === tabKey ? "admin-tab admin-tab--active" : "admin-tab"
                }
                aria-current={activeTab === tabKey ? "page" : undefined}
                onClick={() => handleTabSelect(tabKey)}
              >
                {label}
              </button>
            ))}
          </nav>

          {activeTab !== "audit" && (
            <div className="admin-reason-bar">
              <label htmlFor="moderation-reason" className="admin-reason-label">
                Audit note (optional, stored privately in audit log)
              </label>
              <input
                id="moderation-reason"
                type="text"
                className="profile-input"
                maxLength={500}
                value={reason}
                onChange={(event) => setReason(event.target.value)}
                placeholder="Reason for next moderation action…"
              />
            </div>
          )}

          {errorMsg && (
            <p className="profile-feedback profile-feedback--error" role="alert">
              {errorMsg}
            </p>
          )}
          {noticeMsg && (
            <p className="profile-feedback profile-feedback--success" role="status">
              {noticeMsg}
            </p>
          )}

          {activeTab === "comments" && (
            <div className="admin-section">
              <div className="admin-toolbar">
                <label htmlFor="comment-status-filter" className="admin-filter-label">
                  Visibility
                </label>
                <select
                  id="comment-status-filter"
                  className="admin-select"
                  value={commentFilter}
                  onChange={(event) => {
                    setOffset(0);
                    setCommentFilter(event.target.value as CommentStatusFilter);
                  }}
                >
                  <option value="all">All comments</option>
                  <option value="visible">Visible only</option>
                  <option value="hidden">Hidden only</option>
                </select>
                <span className="admin-count">{total} total</span>
              </div>

              {isLoading && comments.length === 0 ? (
                <p className="admin-empty">Loading comments…</p>
              ) : comments.length === 0 ? (
                <p className="admin-empty">No comments match this filter.</p>
              ) : (
                <ul className="admin-record-list">
                  {comments.map((item) => (
                    <li key={item.id} className="admin-record">
                      <div className="admin-record-head">
                        <span className="admin-record-author">
                          {item.author_display_name}{" "}
                          <span className="annotation-entry-handle">@{item.author_username}</span>
                        </span>
                        <span
                          className={
                            item.moderation_status === "hidden"
                              ? "admin-badge admin-badge--warn"
                              : "admin-badge"
                          }
                        >
                          {item.moderation_status}
                        </span>
                      </div>
                      <blockquote className="annotation-quote">
                        &ldquo;{item.selected_text}&rdquo;
                      </blockquote>
                      <p className="admin-record-body">{item.body}</p>
                      <div className="admin-record-footer">
                        <span className="admin-timestamp">{formatTimestamp(item.created_at)}</span>
                        <button
                          type="button"
                          className="annotation-inline-btn"
                          disabled={busyKey === `cmt-${item.id}`}
                          onClick={() => void handleToggleComment(item)}
                        >
                          {item.moderation_status === "visible" ? "Hide" : "Restore"}
                        </button>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}

          {activeTab === "annotations" && (
            <div className="admin-section">
              <div className="admin-toolbar">
                <span className="admin-count">{total} active annotations</span>
              </div>

              {isLoading && annotations.length === 0 ? (
                <p className="admin-empty">Loading annotations…</p>
              ) : annotations.length === 0 ? (
                <p className="admin-empty">No active annotations found.</p>
              ) : (
                <ul className="admin-record-list">
                  {annotations.map((item) => (
                    <li key={item.id} className="admin-record">
                      <div className="admin-record-head">
                        <span className="admin-record-author">
                          {item.author_display_name}{" "}
                          <span className="annotation-entry-handle">@{item.author_username}</span>
                        </span>
                        <span className="admin-badge">
                          {item.kind} · {item.comment_count}{" "}
                          {item.comment_count === 1 ? "comment" : "comments"}
                        </span>
                      </div>
                      <blockquote className="annotation-quote">
                        &ldquo;{item.selected_text}&rdquo;
                      </blockquote>
                      {item.body && <p className="admin-record-body">{item.body}</p>}
                      <div className="admin-record-footer">
                        <span className="admin-timestamp">{formatTimestamp(item.created_at)}</span>
                        <button
                          type="button"
                          className="annotation-inline-btn annotation-inline-btn--danger"
                          disabled={busyKey === `ann-${item.id}`}
                          onClick={() => void handleDeleteAnnotation(item)}
                        >
                          {busyKey === `ann-${item.id}` ? "Removing…" : "Remove"}
                        </button>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}

          {activeTab === "users" && (
            <div className="admin-section">
              <form className="admin-toolbar" onSubmit={handleUserSearchSubmit}>
                <label htmlFor="admin-user-search" className="visually-hidden">
                  Search users
                </label>
                <input
                  id="admin-user-search"
                  type="search"
                  className="profile-input admin-search-input"
                  value={userSearchInput}
                  onChange={(event) => setUserSearchInput(event.target.value)}
                  placeholder="Search username or display name…"
                />
                <select
                  aria-label="Filter by account status"
                  className="admin-select"
                  value={userStatusFilter}
                  onChange={(event) => {
                    setOffset(0);
                    setUserStatusFilter(event.target.value as UserStatusFilter);
                  }}
                >
                  <option value="all">All statuses</option>
                  <option value="active">Active</option>
                  <option value="suspended">Suspended</option>
                </select>
                <select
                  aria-label="Filter by role"
                  className="admin-select"
                  value={userRoleFilter}
                  onChange={(event) => {
                    setOffset(0);
                    setUserRoleFilter(event.target.value as UserRoleFilter);
                  }}
                >
                  <option value="all">All roles</option>
                  <option value="READER">READER</option>
                  <option value="ADMIN">ADMIN</option>
                </select>
                <button type="submit" className="ghost-control ghost-control--paper">
                  Search
                </button>
                <span className="admin-count">{total} users</span>
              </form>

              {isLoading && users.length === 0 ? (
                <p className="admin-empty">Loading users…</p>
              ) : users.length === 0 ? (
                <p className="admin-empty">No matching reader accounts.</p>
              ) : (
                <ul className="admin-record-list">
                  {users.map((item) => {
                    const isSelf = item.id === auth.user?.id;
                    return (
                      <li key={item.id} className="admin-record">
                        <div className="admin-record-head">
                          <span className="admin-record-author">
                            {item.display_name}{" "}
                            <span className="annotation-entry-handle">@{item.username}</span>
                            {isSelf && <span className="admin-self-tag"> (you)</span>}
                          </span>
                          <div className="admin-badges">
                            <span className="admin-badge">{item.role}</span>
                            <span
                              className={
                                item.status === "suspended"
                                  ? "admin-badge admin-badge--warn"
                                  : "admin-badge"
                              }
                            >
                              {item.status}
                            </span>
                          </div>
                        </div>
                        <div className="admin-record-footer">
                          <span className="admin-timestamp">
                            Joined {formatTimestamp(item.created_at)}
                          </span>
                          <div className="annotation-entry-actions">
                            <button
                              type="button"
                              className="annotation-inline-btn"
                              disabled={isSelf || busyKey === `role-${item.id}`}
                              onClick={() => void handleToggleUserRole(item)}
                            >
                              {item.role === "ADMIN" ? "Demote to READER" : "Promote to ADMIN"}
                            </button>
                            <button
                              type="button"
                              className={
                                item.status === "active"
                                  ? "annotation-inline-btn annotation-inline-btn--danger"
                                  : "annotation-inline-btn"
                              }
                              disabled={isSelf || busyKey === `status-${item.id}`}
                              onClick={() => void handleToggleUserStatus(item)}
                            >
                              {item.status === "active" ? "Suspend" : "Reactivate"}
                            </button>
                          </div>
                        </div>
                      </li>
                    );
                  })}
                </ul>
              )}
            </div>
          )}

          {activeTab === "audit" && (
            <div className="admin-section">
              <form className="admin-toolbar" onSubmit={handleAuditFilterSubmit}>
                <label htmlFor="admin-audit-action" className="visually-hidden">
                  Filter by action
                </label>
                <input
                  id="admin-audit-action"
                  type="text"
                  className="profile-input admin-search-input"
                  value={auditActionInput}
                  onChange={(event) => setAuditActionInput(event.target.value)}
                  placeholder="Exact action (e.g. user.suspended, comment.hidden)…"
                />
                <button type="submit" className="ghost-control ghost-control--paper">
                  Filter
                </button>
                <span className="admin-count">{total} events</span>
              </form>

              {isLoading && auditEvents.length === 0 ? (
                <p className="admin-empty">Loading audit ledger…</p>
              ) : auditEvents.length === 0 ? (
                <p className="admin-empty">No audit events recorded for this filter.</p>
              ) : (
                <ul className="admin-record-list">
                  {auditEvents.map((evt) => (
                    <li key={evt.id} className="admin-record">
                      <div className="admin-record-head">
                        <span className="admin-audit-action">{evt.action}</span>
                        <span className="admin-timestamp">{formatTimestamp(evt.created_at)}</span>
                      </div>
                      <p className="admin-audit-meta">
                        Actor: {evt.actor_username ? `@${evt.actor_username}` : "system / cli"} ·
                        Target: {evt.target_type}
                        {evt.target_id ? ` (${evt.target_id.slice(0, 8)}…)` : ""}
                      </p>
                      {evt.metadata && Object.keys(evt.metadata).length > 0 && (
                        <p className="admin-audit-details">
                          {Object.entries(evt.metadata)
                            .map(([k, v]) => `${k}: ${String(v)}`)
                            .join(" · ")}
                        </p>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}

          {(hasPrev || hasNext) && (
            <nav className="admin-pagination" aria-label="Moderation pagination">
              <button
                type="button"
                className="ghost-control ghost-control--paper"
                disabled={!hasPrev}
                onClick={() => setOffset((prev) => Math.max(0, prev - PAGE_SIZE))}
              >
                Previous
              </button>
              <span className="admin-count">
                Showing {offset + 1}–{Math.min(offset + PAGE_SIZE, total)} of {total}
              </span>
              <button
                type="button"
                className="ghost-control ghost-control--paper"
                disabled={!hasNext}
                onClick={() => setOffset((prev) => prev + PAGE_SIZE)}
              >
                Next
              </button>
            </nav>
          )}
        </section>
      </main>
    </div>
  );
}
