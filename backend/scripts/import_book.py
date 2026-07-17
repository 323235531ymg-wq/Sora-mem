"""CLI: import a TXT/EPUB book into the co-reading tables.
Run: cd ~/sora/backend && PYTHONPATH=. ./venv/bin/python scripts/import_book.py <file> [--title T] [--author A] [--tags a,b,c]
"""
import argparse
import asyncio

from app.services.book_import import import_book


def main():
    ap = argparse.ArgumentParser(description="Import a TXT/EPUB book into co-reading tables")
    ap.add_argument("path", help="path to .txt or .epub file")
    ap.add_argument("--title", default=None)
    ap.add_argument("--author", default=None)
    ap.add_argument("--tags", default=None, help="comma-separated tags")
    args = ap.parse_args()

    tags = [t.strip() for t in args.tags.split(",") if t.strip()] if args.tags else []
    result = asyncio.run(import_book(args.path, title=args.title, author=args.author, tags=tags))
    print("[import_book] done:")
    for key, value in result.items():
        print(f"  {key}: {value}")


if __name__ == "__main__":
    main()
