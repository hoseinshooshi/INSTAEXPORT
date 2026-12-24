# InstaExport

A small local Python tool to export the latest Instagram posts from a public profile.

## What it does

- Downloads the latest 20 posts by default.
- Saves images, carousel media, and videos.
- Saves each post caption as `description.txt`.
- Creates an Excel-friendly `posts.csv` with date, caption, hashtags, post URL, media paths, and download status.

## Windows setup

```powershell
git clone https://github.com/hoseinshooshi/instaexport.git
cd instaexport

py -m venv .venv
.\.venv\Scripts\Activate.ps1

python -m pip install -r requirements.txt
python main.py INSTAGRAM_USERNAME
```

You can also paste a full profile URL:

```powershell
python main.py https://www.instagram.com/INSTAGRAM_USERNAME/
```

Export more or fewer posts:

```powershell
python main.py INSTAGRAM_USERNAME --limit 20
```

Choose another output folder:

```powershell
python main.py INSTAGRAM_USERNAME --output exports
```

## Output

```text
downloads/
└── instagram_username/
    ├── posts.csv
    ├── POST_SHORTCODE_1/
    │   ├── description.txt
    │   └── downloaded media...
    └── POST_SHORTCODE_2/
        ├── description.txt
        └── downloaded media...
```

## Notes

- The first version targets public profiles; it does not bypass private-account access controls.
- Instagram may require a login or temporarily limit automated requests. If that happens, stop and try again later rather than repeatedly retrying.
- Use downloaded content only where you have the right to do so and in line with Instagram's terms and applicable copyright rules.

## Error handling and recovery

The exporter retries individual Instagram requests up to three times with increasing delays. If one post cannot be read or downloaded, it records the error in `posts.csv` and continues where possible.

The CSV is saved after every processed post, so posts already collected remain available if a later request fails. At the end, the terminal summary shows how many posts were recorded, how many completed successfully, how many had media files, and how many had errors.

Instagram can still temporarily block or interrupt requests. Repeated connection failures may stop post discovery to avoid an endless retry loop; rerun the same command later to try again.
