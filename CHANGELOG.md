# Changelog

All notable changes to this project are documented here.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## 0.3.0 - 2026-12-18

### Added

- **Collapsible post sections** — `Section` (`board/migrations/0005_section.py`) stores a `name`
  capped at 150 characters and a `position`, ordered by `('position', 'id')`; `Post.section` is a
  nullable foreign key with `on_delete=SET_NULL`, so deleting a section keeps its posts on the board
  under `Uncategorized`. The index groups posts under native `<details class="post-section">`
  elements in section order, newest first inside each group, with a post count and texts for an empty
  section; Expand all / Collapse all buttons sit above the list and the open/closed state is kept per
  section id in `localStorage` (`djbb.sections.collapsed`) while the native element still works
  without JavaScript. Staff manage sections at `/sections/` — `section_list`, `section_create`,
  `section_update`, `section_move` and `section_delete` — behind the same split as `/members/` (guest
  to login, signed-in non-staff `403`), and the header shows the link only for staff. A move locks the
  ordered rows in a transaction, swaps one neighbour and rewrites positions to `1..n`. `SectionAdmin`
  also registers sections in `/admin/` with inline `position` editing and a post count. `PostForm`
  offers an optional `Section` picker so any signed-in writer can file their own post, while only
  staff can create, rename, reorder or delete sections; `PostAdmin` shows the section too.
  `seed_board` creates `Literature reviews` first and `Other stuff` second and files ten of the twenty
  seeded posts under each.
- **Section rules in the test suite** — eight new cases in `board/tests.py` (`SectionTests`) cover the
  guest redirect and non-staff `403`, create and rename with the 150-character cap, moving up and
  down with end no-ops, deleting without losing posts, the collapsible index markup and ordering,
  assigning and clearing a section through the post form, and the seeder's two sections; the suite is
  now 96 cases.

## 0.2.0 - 2026-12-15

### Added

- **Thanks on posts, counted on the public profile** — every signed-in writer can thank a post from
  its thread (`POST /post/<pk>/thank/`, `views.post_thank`): the `Thank` model (`0004_thank`) holds
  one row per writer and post under a unique constraint, and a second POST takes the row back, so
  the button reads `thank` / `unthank`. A guest sees the count but no form; a guest POST is sent to
  login and a logged-in GET is a 405. The count shows on `/` and the thread, and `page` rides along
  in a hidden field so a thank on page two of replies returns to page two. `/user/<username>/` prints
  `N thanks received` — the total across that writer's posts — for every visitor, staff or not.
- **Ten replies to a page** — every comment list is now a page of ten, oldest first: the thread at
  `/post/<pk>/` and the staff list at `/admin/board/comment/`. `Comment.PER_PAGE` holds the number and
  `Comment.Meta.ordering` is `('created_at', 'id')`, which is the one definition the thread, the staff
  list and the inline under a post read, so none of them can disagree about which reply came first —
  and `id` belongs there because a comment has no `updated_at`, so a pair stamped in the same instant
  would otherwise move across a page boundary between two looks. The ordering is the only thing
  `0003_alter_comment_options` settles: no column changes and no row is written. Paging goes through
  `Paginator(...).get_page()`, which answers a page that does not exist with the last page that does,
  and one that is not a number with the first, so `?page=99` on a three-reply thread cannot reply with
  an empty list under the words "No comments yet." The pager itself is markup here rather than a
  package — `«` to the first page, `‹ previous`, `next ›`, `»` to the last, and whichever end has
  nowhere to go prints as a dimmed `pager-off` word instead of a link back to the page already on
  screen — with the two rules `base.html`'s single inline `<style>` needed to lay it out. A reply
  redirects to the page that holds it, so its author is not sent back to what they had already read,
  and `page` stays out of the URL while one page is all there is. Two lists keep Django's own shape:
  the staff changelist pages through `list_per_page`, so it brings its own markup and its own
  bounce-to-the-first-page for a wild `?p=`, and the comment inline under a post cannot be paged at
  all, because an inline is rendered whole.
- **The roll-call prints the value it sorts by, and lets an admin change a type** — `member_list` had
  always computed `last_activity` and thrown it away; the table now shows it in a `Last action`
  column, rendered `Y-m-d H:i` like every other timestamp on the board, so the column and the order
  are one number and cannot drift apart. The same table gained an action column: every row but the
  visitor's own ends in a `make admin` / `make member` button that posts to
  `POST /members/<pk>/role/` (`views.member_role`, id-addressed like every other write URL here).
  `require_POST` sits under `login_required`, so a logged-in GET is a `405` rather than a second way
  to write; a writer who is not staff gets the same `403` as the page itself, since the quiet
  redirect the post views use would read as success to a forged request, and a page that lists every
  account has nothing left to hide. `is_staff` is the only field touched, and
  `save(update_fields=['is_staff'])` is what makes that true: neither password, nor e-mail, nor
  `date_joined`, nor `is_superuser` can ride along — a superuser stays something only
  `/admin/auth/user/` hands out. Self-lockout is designed out rather than warned about: the template
  draws no button on the acting admin's own row, and a POST naming that pk is a `403`. The surviving
  row reports itself through the messages framework (`donne is now an admin.`), which `base.html`
  already rendered.
- **A members list, sorted by last activity** — `/members/` is one plain table of every writer:
  avatar, name, and type (`admin` or `member`), the most recent activity at the top. `member_list`
  annotates `last_activity` with
  `Coalesce(Greatest(Max('post__created_at'), Max('comment__created_at')), F('date_joined'))`, so a
  writer is placed by their newest post or newest reply, and someone who has never written at all by
  the day they joined. The page is staff-only and the refusal is split the way the admin's
  is: `login_required` sends a guest to `/login/?next=/members/`, and a writer who is not staff is
  met with `raise PermissionDenied` inside the view — Django 6's `user_passes_test` has no
  `raise_exception` argument any more, so on its own it would only ever redirect. The only way in is
  the users figure in the footer panel, which becomes a link for `user.is_staff` and stays plain
  text for everybody else. `base.html` gained the `table` and `th, td` rules the board had no use
  for until this page.
- **The profile page shows the current avatar at its full size** — the signed-in user's own picture
  on `/profile/` was the 24×24 header size, sitting inline before their name. It is now the 100×100
  the file actually is, in the `avatar-full` circle the member page already used, with
  `username · e-mail` moved to its own line underneath.
- **Board counts in the footer** — a small bordered panel above the credit line on every page:
  `5 users · 8 comments · 20 topics`. A topic is a post, since this board has no separate
  thread or category model, so the three figures are members, replies and topics.
  `board/context_processors.py:board_stats` puts them in the template context site-wide, which
  keeps `base.html` honest without each view remembering to pass a count, and the numbers are
  queried per request rather than cached: three indexed `COUNT`s on tables this small cost less
  than anything that could go stale.
- **A page per member** — `/user/<username>/` shows one writer's avatar at its full 100×100 beside
  their name, and every avatar on the board (post author, comment author, on the index and on a
  thread) now links to it. The e-mail line on that page renders only for `request.user.is_staff`,
  so anonymous visitors and fellow writers see a face and a name.
- **A 404 that speaks board** — `/post/<pk>/` with no post behind it now renders
  `board/post_missing.html` ("That topic does not exist, or it has been deleted") with a
  two-second `<meta http-equiv="refresh">` back to the index, plus a link for anyone who wants it
  sooner. `post_detail` returns the page instead of raising `Http404`, because Django's technical
  404 page replaces any `handler404` while `DEBUG` is on; the response still carries status 404.
- **Read-only profiles in the admin** — `/admin/board/profile/` lists every writer's avatar, name
  and e-mail, searchable, with the one-to-one joined so the list does not fetch users row by row.
  `ProfileAdmin` refuses add, change and delete, which is what puts Django's change page into its
  view-only mode: no save button, the fields rendered as text, and every field declared in
  `readonly_fields` because that is the only way a method column reaches the form at all. Editing
  accounts stays with Django's own user admin.
- **Change password on `/profile/`** — Django's `PasswordChangeForm` (current password checked
  against the stored hash, `AUTH_PASSWORD_VALIDATORS` run over the new one) rendered under the
  avatar picker. The page now holds two forms and the pressed button decides which is bound, so a
  rejected password leaves the picker alone and saving an avatar never asks for the old one;
  `update_session_auth_hash` keeps the visitor signed in through their own change, and the result
  is announced through `django.contrib.messages`, which `base.html` now renders.
- **`Deploying to Neon` walkthrough in `README.md`** — one ordered pass from an empty project to a
  running board: link the project and apply the policy, hand the app its two variables, migrate,
  seed, and keep the schema in sync afterwards. It says plainly that `neon deploy` applies
  `neon.ts` to a branch and is not app hosting, that the CLI's browser callback never lands on a
  headless host so an API key carries the auth, that the pulled `.env` can supply `DATABASE_URL`
  while `.env.local` keeps `SECRET_KEY`, and that a project IP allow list fails as a timeout
  rather than an auth error. The production section gains a `pg_dump` backup against the direct
  endpoint and two Neon items in its checklist.
- **Avatars for every user** — the four 100×100 presets committed to `board/static/avatars` are the
  floor: signup requires a pick, an upload submitted with it wins and is centre-cropped and
  re-encoded by Pillow in its own container, and `/profile/` changes either later. Stored values are
  kept to two shapes — a whitelisted preset basename or `uploads/{id}.{jpeg,png,webp}` — and that
  regex is what gates deletion, so no row can ever name a traversal path or another user's file.
  The column lives on `board.Profile`, because `auth.User` cannot take one without swapping
  `AUTH_USER_MODEL`; it is `NOT NULL` behind a backfill that rotates the presets by `id % 4`, the
  same rule `preset_for_id()` applies in the `post_save` receiver. Avatars render beside every
  author on the board, in the header (which now links to `/profile/`) and in the admin's author
  column. Pillow is a new requirement, and `seed_board` fills an empty database with four writers,
  twenty notes on 17th-century poetry across three themes, and replies between them.
- **Footer on every page** — "Designed and developed by Ivan Deus" with a link to
  `https://github.com/IvanDeus`, rendered in `base.html` below the content block.
- **Signup view** — new user registration at `/signup/` with username, email (no confirmation needed), and password fields (min 6 chars). Auto-log in after successful registration. `RegistrationForm` validates uniqueness of usernames.
- **`SECRET_KEY` moved to the environment** — `config/settings.py` now reads
  `os.environ["SECRET_KEY"]`; the literal is gone from the file. A fresh key lives in the
  gitignored `.env.local`, and `.env.example` documents both required values. The previously
  committed key is burned — rotate it on any real host.
- **Neon Postgres 18 support** — the database is selected by the `DATABASE_URL` environment
  variable (Neon pooled connection string). `config/settings.py` loads `.env.local` / `.env`
  through `python-dotenv`, parses the URL, and passes query params (`sslmode=require`,
  `channel_binding=require`) through to `psycopg2` as connection `OPTIONS`. `DATABASE_URL` is the only
  way the app is handed a database. `neon.ts` + `package.json` added by `neon init`; `npm run build` runs
  Django's system check. Verified against a live
  Neon project: `migrate` applied all 12 tables, signup / login / post / comment round-tripped
  over HTTP on `PostgreSQL 18.6`. `README.md` documents pulling the connection string from the
  Neon console (project → Connection Details) — the CLI's browser OAuth callback never lands
  on a headless VDS, where `neon login` times out; an API key is the non-interactive fallback.
  A "Deploying the schema to Neon" section covers `migrate` + vendor/table verification +
  `createsuperuser`, and the per-branch, re-run-after-every-model-change caveats.
- **Production run guide** — a "Running in production" section in `README.md` covering the
  `config/settings_prod.py` overlay pattern, uvicorn against `config.asgi:application`, static files,
  `pg_dump` backups, retiring the seeded accounts, systemd, nginx, and `check --deploy`.
- **`.gitignore`** — Python caches, virtualenvs, local settings, environment files and keys, coverage
  and packaging output, editor and OS droppings.

### Changed

- **PostgreSQL is the only database** — `config/settings.py` builds one connection from `DATABASE_URL`
  and raises `ImproperlyConfigured` when that variable is missing or left empty, so the engine is never
  chosen by accident and no command can start against a database nobody picked. `check` opens no
  connection, which makes `python manage.py check` — the command `npm run build` runs — the cheap proof
  the guard fires. The URL's query params still pass through to `psycopg2` as `OPTIONS`, and a local
  cluster is now written up beside Neon rather than as a preference: it is also the only place the test
  suite may create a database, since the runner takes host and role from the same `DATABASE_URL`.

## 0.1.0 - 2026-10-20

Initial working release: a complete, minimal bulletin board running on Django 6.1 with SQLite.

### Added

- **`board` app** — the whole application, scaffolded with `startapp`.
- **`Post` model** — `title`, `body`, `author` FK to `AUTH_USER_MODEL` (`CASCADE`), and an
  `auto_now_add` `created_at`. Migration `board/0001_initial` creates it.
- **`Comment` model** — `post` FK with `related_name='comments'`, `author` FK, `body`, and
  `created_at`. Deleting a post removes its comments.
- **Post index** at `/` — newest first, showing author, timestamp, comment count, and a body
  truncated to 240 characters.
- **Post detail** at `/post/<pk>/` — full body plus the comment thread.
- **Commenting** — `CommentForm` on the detail page; the author is taken from `request.user`,
  never from the submitted form, so a crafted `author=` field cannot impersonate anyone.
- **Create / edit / delete** — `POST /post/new/`, `/post/<pk>/edit/`, and `/post/<pk>/delete/`
  with a confirmation step before removal.
- **Author-or-staff permission rule** — a single `_can_manage()` helper in `board/views.py`
  gates editing and deleting. Unauthorised requests redirect to the post instead of returning
  403, so URLs do not disclose which posts belong to other people.
- **Login and logout** — Django's `LoginView` with a `registration/login.html` template, and
  `LogoutView` reached through a POST form as Django 5+ requires.
- **Session-based auth gating** — `@login_required` on write views; anonymous visitors can read
  but are redirected to `/login/?next=...` when they try to post.
- **Django admin registration** — `PostAdmin` with `title / author / created_at` list display and
  `Comment` inlined; standalone `CommentAdmin` too.
- **Base template with inline CSS** — header, navigation, and authenticated-user strip. No static
  assets, no CSS framework.
- **`README.md`** — setup, routes, permissions model, and project layout.

### Changed

- `config/settings.py` — registered `board` in `INSTALLED_APPS`, set `ALLOWED_HOSTS = ['*']` for
  all-interface binding, pinned `DEFAULT_AUTO_FIELD` to `BigAutoField` to silence the
  `startapp` warning, and added `LOGIN_URL` / `LOGIN_REDIRECT_URL` / `LOGOUT_REDIRECT_URL`.
- `config/urls.py` — replaced the starter admin-only URLconf with the board routes and auth views.

### Notes

- Database is a single SQLite file, `db.sqlite3`, at the repository root.
- The server is intended to run as `python manage.py runserver 0.0.0.0:7111`.
- `DEBUG = True`, weak seeded passwords, and no rate limiting make this development-only. It was
  verified working but never hardened.
- `board/tests.py` remains the empty `startapp` stub — no automated tests yet.

### Verified

Behaviour was checked against a live server over HTTP, not just by reading the code:

- Anonymous `GET /` → 200; anonymous `GET /post/new/` → 302 to the login page.
- Correct credentials log in; a wrong password re-renders the form with an error and no session.
- `user` created a post, added a comment, and edited their own post.
- A spoofed `author=` field in the comment POST was ignored — the comment stayed attributed to
  the logged-in user.
- `admin` saw edit/delete links on `user`'s post and could reach `/admin/`; `user` could not.
- `user` requesting edit or delete on an admin-owned post was redirected away.
- `admin` deleting a post removed it, and the detail page then returned 404.
