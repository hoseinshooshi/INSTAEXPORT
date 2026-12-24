from __future__ import annotations

import argparse
import csv
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any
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
    # Keep order while removing duplicates.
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


def export_profile(username: str, limit: int, output_dir: Path) -> Path:
    profile_dir = output_dir / username
    profile_dir.mkdir(parents=True, exist_ok=True)

    # Instaloader handles Instagram requests, carousels, image/video files,
    # and rate-aware request timing. Each post is downloaded to its own folder.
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

        for index, post in enumerate(profile.get_posts(), start=1):
            if index > limit:
                break

            shortcode = post.shortcode
            post_dir = profile_dir / shortcode
            post_dir.mkdir(parents=True, exist_ok=True)

            caption = post.caption or ""
            date_value = post.date_utc
            if isinstance(date_value, datetime):
                published_at = date_value.strftime("%Y-%m-%d %H:%M:%S")
            else:
                published_at = str(date_value)

            status = "ok"
            print(f"[{index}/{limit}] Downloading {shortcode} ...")

            try:
                loader.download_post(post, target=str(post_dir))
            except Exception as exc:
                status = f"download_error: {type(exc).__name__}"
                print(f"  Warning: {exc}")

            # Save the caption beside the downloaded media, including when
            # Instagram allows metadata access but media download fails.
            description_file = post_dir / "description.txt"
            description_file.write_text(caption, encoding="utf-8")

            media_files = collect_media_files(post_dir)
            rows.append(
                {
                    "post_number": index,
                    "shortcode": shortcode,
                    "published_at_utc": published_at,
                    "post_type": getattr(post, "typename", ""),
                    "caption": caption,
                    "hashtags": extract_hashtags(caption),
                    "post_url": post.url,
                    "media_files": relative_paths(media_files),
                    "download_status": status,
                }
            )

            print(f"  Saved {len(media_files)} media file(s).")

    except KeyboardInterrupt:
        print("\nInterrupted. Saving the posts collected so far...")
    except Exception as exc:
        print(f"\nInstagram could not provide the profile/posts: {exc}", file=sys.stderr)
        print("A public profile may still require login, or Instagram may be rate-limiting requests.", file=sys.stderr)
    finally:
        loader.close()

    csv_path = profile_dir / "posts.csv"
    with csv_path.open("w", newline="", encoding="utf-8-sig") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)

    print("\n----------------------------------------")
    print(f"Exported posts: {len(rows)}")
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
        help="Maximum number of recent posts to export (default: 20).",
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
