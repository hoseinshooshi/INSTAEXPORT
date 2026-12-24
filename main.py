from __future__ import annotations

import argparse
import csv
import re
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterator
from urllib.parse import urlparse

import instaloader


MEDIA_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".mp4", ".mov"}
CSV_COLUMNS = [
    "post_number",
    "shortcode",
    "published_at_utc",
    "post_type",
    "caption",
    "hashtags",
    "post_url",
    "media_files",
    "download_status",
]
RETRY_ATTEMPTS = 3
RETRY_BASE_DELAY_SECONDS = 3
MAX_CONSECUTIVE_ITERATOR_ERRORS = 3


@dataclass
class PostFetchError:
    """An error raised while Instaloader was fetching the next post."""
    shortcode: str | None
    error: Exception


def normalize_username(value: str) -> str:
    """Accept an Instagram username, @username, or profile URL."""
    value = value.strip()

    if "instagram.com" in value:
        parsed = urlparse(value if "://" in value else f"https://{value}")
        parts = [part for part in parsed.path.split("/") if part]
        if not parts:
            raise ValueError("Instagram profile URL does not contain a username.")
        value = parts[0]

    value = value.lstrip("@").strip().strip("/")
    if not re.fullmatch(r"[A-Za-z0-9._]+", value):
        raise ValueError("Enter a valid Instagram username or profile URL.")

    return value


def extract_hashtags(caption: str) -> str:
    tags = re.findall(r"(?<!\w)#([\w\u200c\u0600-\u06FF]+)", caption, flags=re.UNICODE)
    unique_tags = list(dict.fromkeys(tags))
    return " ".join(f"#{tag}" for tag in unique_tags)


def relative_paths(files: list[Path]) -> str:
    paths: list[str] = []
    for file_path in files:
        try:
            paths.append(file_path.resolve().relative_to(Path.cwd().resolve()).as_posix())
        except ValueError:
            paths.append(str(file_path.resolve()))
    return " | ".join(paths)


def collect_media_files(post_dir: Path) -> list[Path]:
    if not post_dir.exists():
        return []
    return sorted(
        (
            path
            for path in post_dir.iterdir()
            if path.is_file() and path.suffix.lower() in MEDIA_EXTENSIONS
        ),
        key=lambda path: path.name.lower(),
    )


def retry_operation(
    description: str,
    operation: Callable[[], Any],
    attempts: int = RETRY_ATTEMPTS,
) -> Any:
    """Retry a request a few times with increasing delays."""
    for attempt in range(1, attempts + 1):
        try:
            return operation()
        except KeyboardInterrupt:
            raise
        except Exception as exc:
            if attempt >= attempts:
                raise
            delay = RETRY_BASE_DELAY_SECONDS * attempt
            print(
                f"  Retry {attempt}/{attempts - 1} for {description} "
                f"after {type(exc).__name__}: waiting {delay}s..."
            )
            time.sleep(delay)


def read_post_field(
    post: Any,
    field_name: str,
    default: Any,
    errors: list[str],
    shortcode: str,
) -> Any:
    """Read potentially lazy Instaloader fields without losing the whole post."""
    try:
        return retry_operation(
            f"{shortcode} ({field_name})",
            lambda: getattr(post, field_name),
        )
    except Exception as exc:
        errors.append(f"{field_name}_{type(exc).__name__}")
        print(f"  Could not read {field_name} for {shortcode}: {exc}")
        return default


def extract_shortcode_from_error(error: Exception) -> str | None:
    match = re.search(r"/(?:p|reel|tv)/([A-Za-z0-9_-]+)", str(error))
    return match.group(1) if match else None


def iter_posts_resilient(profile: Any, limit: int) -> Iterator[Any | PostFetchError]:
    """
    Iterate profile posts. If fetching a page fails, restart the iterator,
    skip already-seen posts, and skip a shortcode identified in the failed URL.
    """
    seen_shortcodes: set[str] = set()
    attempted_posts = 0
    consecutive_errors = 0

    while attempted_posts < limit:
        iterator = iter(profile.get_posts())

        while attempted_posts < limit:
            try:
                post = next(iterator)
            except StopIteration:
                return
            except KeyboardInterrupt:
                raise
            except Exception as exc:
                consecutive_errors += 1
                failed_shortcode = extract_shortcode_from_error(exc)

                print(
                    f"\nWarning: Instagram failed while fetching the next post "
                    f"({type(exc).__name__}): {exc}"
                )

                if failed_shortcode and failed_shortcode not in seen_shortcodes:
                    seen_shortcodes.add(failed_shortcode)
                    attempted_posts += 1
                    yield PostFetchError(failed_shortcode, exc)

                if consecutive_errors >= MAX_CONSECUTIVE_ITERATOR_ERRORS:
                    print(
                        "Stopping post discovery after repeated connection errors. "
                        "All previously collected rows have been saved."
                    )
                    return

                delay = RETRY_BASE_DELAY_SECONDS * consecutive_errors
                print(f"Restarting the post list in {delay}s...")
                time.sleep(delay)
                break

            try:
                shortcode = str(post.shortcode)
            except KeyboardInterrupt:
                raise
            except Exception as exc:
                attempted_posts += 1
                consecutive_errors = 0
                yield PostFetchError(None, exc)
                continue

            if shortcode in seen_shortcodes:
                continue

            seen_shortcodes.add(shortcode)
            attempted_posts += 1
            consecutive_errors = 0
            yield post


def save_csv(csv_path: Path, rows: list[dict[str, Any]]) -> None:
    """Write a checkpoint so completed posts survive later failures."""
    with csv_path.open("w", newline="", encoding="utf-8-sig") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


def make_error_row(index: int, shortcode: str | None, error: Exception) -> dict[str, Any]:
    safe_shortcode = shortcode or f"unknown_{index}"
    post_url = (
        f"https://www.instagram.com/p/{shortcode}/"
        if shortcode
        else ""
    )
    return {
        "post_number": index,
        "shortcode": safe_shortcode,
        "published_at_utc": "",
        "post_type": "",
        "caption": "",
        "hashtags": "",
        "post_url": post_url,
        "media_files": "",
        "download_status": f"fetch_error: {type(error).__name__}",
    }


def export_profile(username: str, limit: int, output_dir: Path) -> Path:
    profile_dir = output_dir / username
    profile_dir.mkdir(parents=True, exist_ok=True)
    csv_path = profile_dir / "posts.csv"

    loader = instaloader.Instaloader(
        sleep=True,
        quiet=False,
        dirname_pattern="{target}",
        filename_pattern="{date_utc:%Y-%m-%d_%H-%M-%S}_{shortcode}",
        download_pictures=True,
        download_videos=True,
        download_video_thumbnails=True,
        download_geotags=False,
        download_comments=False,
        save_metadata=False,
        post_metadata_txt_pattern="",
        sanitize_paths=True,
    )

    rows: list[dict[str, Any]] = []

    try:
        print(f"\nConnecting to public profile: @{username}")
        profile = instaloader.Profile.from_username(loader.context, username)
        print(f"Profile found: @{profile.username}")
        print(f"Collecting up to {limit} recent posts...\n")

        for index, item in enumerate(iter_posts_resilient(profile, limit), start=1):
            if isinstance(item, PostFetchError):
                row = make_error_row(index, item.shortcode, item.error)
                rows.append(row)
                save_csv(csv_path, rows)
                print(f"  Skipped an inaccessible post: {row['shortcode']}")
                continue

            post = item
            errors: list[str] = []

            try:
                shortcode = str(post.shortcode)
            except Exception as exc:
                shortcode = f"unknown_{index}"
                errors.append(f"shortcode_{type(exc).__name__}")

            post_dir = profile_dir / shortcode
            post_dir.mkdir(parents=True, exist_ok=True)

            caption = read_post_field(post, "caption", "", errors, shortcode) or ""
            date_value = read_post_field(post, "date_utc", None, errors, shortcode)
            post_type = read_post_field(post, "typename", "", errors, shortcode) or ""
            post_url = read_post_field(
                post,
                "url",
                f"https://www.instagram.com/p/{shortcode}/",
                errors,
                shortcode,
            ) or f"https://www.instagram.com/p/{shortcode}/"

            if isinstance(date_value, datetime):
                published_at = date_value.strftime("%Y-%m-%d %H:%M:%S")
            else:
                published_at = str(date_value or "")

            print(f"[{index}/{limit}] Downloading {shortcode} ...")

            try:
                retry_operation(
                    f"{shortcode} (media download)",
                    lambda: loader.download_post(post, target=str(post_dir)),
                )
            except Exception as exc:
                errors.append(f"download_{type(exc).__name__}")
                print(f"  Media download failed for {shortcode}: {exc}")

            try:
                (post_dir / "description.txt").write_text(caption, encoding="utf-8")
            except Exception as exc:
                errors.append(f"description_file_{type(exc).__name__}")
                print(f"  Could not save description for {shortcode}: {exc}")

            try:
                media_files = collect_media_files(post_dir)
            except Exception as exc:
                media_files = []
                errors.append(f"media_scan_{type(exc).__name__}")
                print(f"  Could not scan downloaded files for {shortcode}: {exc}")

            row_status = "; ".join(errors) if errors else "ok"
            rows.append(
                {
                    "post_number": index,
                    "shortcode": shortcode,
                    "published_at_utc": published_at,
                    "post_type": post_type,
                    "caption": caption,
                    "hashtags": extract_hashtags(caption),
                    "post_url": str(post_url),
                    "media_files": relative_paths(media_files),
                    "download_status": row_status,
                }
            )

            # Save after each post: a later Instagram/network error won't erase this work.
            save_csv(csv_path, rows)
            print(f"  Saved {len(media_files)} media file(s).")

    except KeyboardInterrupt:
        print("\nInterrupted. Saving the posts collected so far...")
    except Exception as exc:
        print(f"\nInstagram could not provide the profile/posts: {exc}", file=sys.stderr)
        print(
            "Instagram may be temporarily unavailable, require login, or be "
            "rate-limiting requests.",
            file=sys.stderr,
        )
    finally:
        try:
            loader.close()
        except Exception:
            pass

    save_csv(csv_path, rows)

    successful = sum(1 for row in rows if row["download_status"] == "ok")
    with_media = sum(1 for row in rows if row["media_files"])
    failed = len(rows) - successful

    print("\n----------------------------------------")
    print(f"Posts recorded: {len(rows)}")
    print(f"Fully successful: {successful}")
    print(f"Posts with media files: {with_media}")
    print(f"Posts with errors / skipped: {failed}")
    print(f"CSV file: {csv_path}")
    print(f"Media folder: {profile_dir}")
    print("----------------------------------------")

    return csv_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Export recent Instagram posts, captions, and media to folders + CSV."
    )
    parser.add_argument(
        "profile",
        nargs="?",
        help="Instagram username, @username, or public profile URL.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=20,
        help="Maximum number of recent post attempts (default: 20).",
    )
    parser.add_argument(
        "--output",
        default="downloads",
        help="Output directory (default: downloads).",
    )
    args = parser.parse_args()

    if args.limit < 1:
        parser.error("--limit must be at least 1.")

    return args


def main() -> int:
    args = parse_args()
    raw_profile = args.profile or input("Instagram username or profile URL: ")

    try:
        username = normalize_username(raw_profile)
    except ValueError as exc:
        print(f"Input error: {exc}", file=sys.stderr)
        return 2

    output_dir = Path(args.output).expanduser().resolve()

    try:
        export_profile(username, args.limit, output_dir)
    except Exception as exc:
        print(f"Export failed: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
