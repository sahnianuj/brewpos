#!/usr/bin/env python3
"""
Generates a realistic product photo for every menu item, locally and for
free: Z-Image-Turbo (Apache 2.0) on Apple Silicon via mflux - the same setup
as the InStock project, reusing its pre-quantized model. Nothing leaves the
machine.

  - Writes webapp/public/menu/<itemId>.webp (384x384, ~20-40 KB each), which
    Vite serves at /menu/<itemId>.webp.
  - Sets "image": "/menu/<itemId>.webp" on each item in
    data/samples/menu_items.json. Only the path goes into Couchbase, never
    the image bytes, so documents stay small and Edge Server doesn't
    replicate images. Run `make seed` afterwards to push the new field.

Each item has its own hand-written prompt (PROMPTS below) and a fixed seed,
so re-running reproduces the same picture. Existing images are kept unless
--force; --only DRINK_003,FOOD_104 regenerates specific ones (add --seed N
for a different take on one you don't like).

Setup (once, `make images` does it):
  python3.11 -m venv .venv-images && .venv-images/bin/pip install mflux
  # model - already there if InStock ran; otherwise:
  .venv-images/bin/mflux-save -m z-image-turbo -q 4 --path ~/.cache/instock-models/z-image-turbo-q4
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MENU_JSON = ROOT / "data" / "samples" / "menu_items.json"
OUT_DIR = ROOT / "webapp" / "public" / "menu"
DEFAULT_MODEL_PATH = Path.home() / ".cache" / "instock-models" / "z-image-turbo-q4"
GEN_SIZE = 768  # generated size; downscaled to SIZE for sharpness
SIZE = 384    # final tile size

STYLE = ("professional food photography, commercial menu photo, soft natural window light, "
         "shallow depth of field, warm tones, clean light wooden cafe counter, blurred cafe "
         "background, appetizing, highly detailed, photorealistic, 85mm")
# Turbo models ignore negative prompts, so the "don'ts" go in the prompt itself.
AVOID = "no text, no logos, no branding on cups, no people, no hands"

# One realistic description per itemId - what the drink/food actually looks like.
PROMPTS = {
    "DRINK_001": "a caffe latte in a white ceramic cup and saucer, smooth steamed milk with a "
                 "rosetta latte art leaf on top, viewed from a 45 degree angle",
    "DRINK_002": "a cappuccino in a white porcelain cup, tall thick dome of velvety milk foam "
                 "lightly dusted with cocoa powder, saucer and small spoon",
    "DRINK_003": "a hot caramel macchiato in a tall clear glass mug, layers of milk and espresso, "
                 "white foam top with a crosshatch drizzle of golden caramel sauce",
    "DRINK_004": "an iced caramel macchiato in a tall clear plastic cup with ice cubes, distinct "
                 "layers of white milk and dark espresso, caramel drizzle crosshatch on top, "
                 "green straw, condensation droplets",
    "DRINK_005": "a vanilla latte in a tall clear glass mug with a handle, pale creamy latte "
                 "with a thick layer of white foam, vanilla bean pods and a vanilla flower beside it",
    "DRINK_006": "a plain white paper cup of hot black drip coffee, steam rising, a few roasted "
                 "coffee beans scattered on the counter",
    "DRINK_007": "a cold brew coffee in a tall clear glass with large ice cubes, deep dark brown "
                 "coffee, condensation droplets on the glass",
    "DRINK_008": "a vanilla sweet cream cold brew in a tall clear cup over ice, white sweet cream "
                 "cascading and swirling into dark cold brew coffee, condensation",
    "DRINK_009": "a caramel blended iced coffee frappe in a clear plastic dome cup, tall swirl of "
                 "whipped cream on top drizzled with caramel sauce, thick straw",
    "DRINK_010": "a mocha blended iced coffee frappe in a clear plastic dome cup, light brown "
                 "icy blended drink, whipped cream with chocolate sauce drizzle, thick straw",
    "DRINK_011": "a chai tea latte in a rustic ceramic mug, creamy tan colour with foam, "
                 "sprinkle of cinnamon, cinnamon sticks and star anise beside it",
    "DRINK_012": "a matcha green tea latte in a white ceramic cup, vivid green with milk foam "
                 "latte art, small bowl of matcha powder and bamboo whisk beside it",
    "FOOD_101": "a breakfast sandwich on a toasted artisan roll, fried egg patty, crispy bacon "
                "and melted gouda cheese, cut in half showing the layers, on parchment paper",
    "FOOD_102": "a breakfast sandwich on a toasted english muffin with turkey bacon, egg white "
                "patty and melted cheddar cheese, on parchment paper",
    "FOOD_103": "a plain golden flaky butter croissant with a smooth glossy top and no toppings or seeds, "
                "crisp laminated layers, on a small white plate with a few pastry flakes",
    "FOOD_104": "a blueberry muffin with a domed golden top, bursting with blueberries, sugar "
                "crumb topping, in a paper liner on a small plate",
    "FOOD_105": "a whole wheat tortilla breakfast wrap cut in half, showing fluffy egg whites, "
                "green spinach and crumbled white feta cheese inside, on parchment",
    "FOOD_106": "a pain au chocolat chocolate croissant cut in half, golden flaky rectangular "
                "pastry, cross-section showing two thick bars of melted dark chocolate inside, "
                "drizzled with chocolate, on a small white plate",
    "FOOD_107": "a triangular blueberry scone with a white sugar glaze, studded with blueberries, "
                "on a small white plate",
    "FOOD_108": "a large chewy chocolate chip cookie with melted chocolate chunks, golden brown "
                "edges, on a small plate",
    "FOOD_109": "a single round cake pop on a white stick, coated in pink candy icing with "
                "colourful rainbow sprinkles, standing upright",
    "FOOD_110": "a toasted everything bagel sliced in half with thick cream cheese spread, "
                "topped with sesame, poppy seeds, garlic and onion flakes, on a plate",
    "FOOD_111": "a warm ham and cheese croissant, golden flaky croissant with melted swiss "
                "cheese and sliced ham oozing out of the sides, on a plate",
    "FOOD_112": "a breakfast sandwich on a toasted ciabatta roll with a plant-based sausage "
                "patty, fried egg and melted cheddar cheese, on parchment paper",
}


def load_model(model_path: str, steps: int):
    # mflux's CLI parser reads sys.argv; build the args the same way InStock does.
    from mflux.models.z_image.cli.z_image_turbo_generate import ZImageTurboCommand, build_parser

    model_args = (["--model", model_path, "--base-model", "z-image-turbo"] if Path(model_path).exists()
                  else ["-q", "4"])  # no saved model: mflux downloads + quantizes (~33 GB download)
    saved, sys.argv = sys.argv, ["mflux", "--prompt", "x", "--width", str(GEN_SIZE), "--height", str(GEN_SIZE),
                                 "--steps", str(steps), "--seed", "1", "--low-ram", *model_args]
    try:
        args = build_parser().parse_args()
    finally:
        sys.argv = saved
    t0 = time.time()
    print(f"Loading Z-Image-Turbo from {model_path}...", flush=True)
    model = ZImageTurboCommand.load(args)
    print(f"  loaded in {time.time() - t0:.0f}s", flush=True)
    return lambda prompt, seed: ZImageTurboCommand.generate(model, args, seed, prompt)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true", help="regenerate images that already exist")
    ap.add_argument("--only", help="comma-separated itemIds to (re)generate, e.g. DRINK_003,FOOD_104")
    ap.add_argument("--seed", type=int, help="override the per-item seed (for a different take)")
    ap.add_argument("--steps", type=int, default=8)
    ap.add_argument("--model-path", default=str(DEFAULT_MODEL_PATH),
                    help="pre-quantized model saved with mflux-save (default: InStock's)")
    args = ap.parse_args()

    items = json.loads(MENU_JSON.read_text())
    missing = [i["itemId"] for i in items if i["itemId"] not in PROMPTS]
    if missing:
        sys.exit(f"No prompt for: {', '.join(missing)} - add them to PROMPTS in {Path(__file__).name}")

    only = set(args.only.split(",")) if args.only else None
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    todo = [i for i in items
            if (only is None or i["itemId"] in only)
            and (args.force or only or not (OUT_DIR / f"{i['itemId']}.webp").exists())]

    if todo:
        from PIL import Image

        generate = load_model(args.model_path, args.steps)
        t_all = time.time()
        for n, item in enumerate(todo, 1):
            item_id = item["itemId"]
            seed = args.seed if args.seed is not None else 1000 + list(PROMPTS).index(item_id)
            t0 = time.time()
            png = OUT_DIR / f"{item_id}.png"
            generate(f"{PROMPTS[item_id]}. {STYLE}. {AVOID}.", seed).save(path=str(png))
            out = OUT_DIR / f"{item_id}.webp"
            with Image.open(png) as img:
                img.convert("RGB").resize((SIZE, SIZE), Image.LANCZOS).save(out, "WEBP", quality=82, method=6)
            png.unlink(missing_ok=True)
            print(f"  [{n}/{len(todo)}] {item_id} {item['name']:<36} "
                  f"{out.stat().st_size // 1024} KB  {time.time() - t0:.1f}s", flush=True)
        print(f"  done in {(time.time() - t_all) / 60:.1f} min")
    else:
        print("All images already exist (use --force or --only to regenerate).")

    # Point the seed data at every image that exists.
    changed = 0
    for item in items:
        path = f"/menu/{item['itemId']}.webp"
        if (OUT_DIR / f"{item['itemId']}.webp").exists() and item.get("image") != path:
            item["image"] = path
            changed += 1
    if changed:
        MENU_JSON.write_text(json.dumps(items, indent=2, ensure_ascii=False) + "\n")
        print(f"Added \"image\" to {changed} item(s) in {MENU_JSON.relative_to(ROOT)} - run `make seed` to push it.")
    total = sum(p.stat().st_size for p in OUT_DIR.glob("*.webp"))
    print(f"{len(list(OUT_DIR.glob('*.webp')))} images in {OUT_DIR.relative_to(ROOT)}, {total / 1024:.0f} KB total.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
