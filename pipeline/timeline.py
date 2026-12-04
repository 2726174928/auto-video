"""Validated plan -> editable OpenFilm. No provider call or rendering on import."""
import html
import math
from pathlib import Path, PurePosixPath, PureWindowsPath
from .io import read_json


def finite(value, name):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite")
    return number


def safe_media_path(project, name):
    raw = str(name)
    relative = PurePosixPath(raw.replace("\\", "/"))
    if not raw or ":" in raw or relative.is_absolute() or PureWindowsPath(raw).drive or ".." in relative.parts or "#" in raw or "?" in raw:
        raise ValueError(f"Media must stay inside the project: {name}")
    target = (Path(project) / relative).resolve()
    if not target.is_relative_to(Path(project).resolve()):
        raise ValueError("Media symlink escapes the project")
    return target


def crop_parameters(crop, width=1080, height=1920):
    z = finite(crop.get("zoom", 1), "zoom")
    x, y = finite(crop.get("x", .5), "crop.x"), finite(crop.get("y", .5), "crop.y")
    if z < 1 or z > 8 or not .5/z - 1e-9 <= x <= 1-.5/z + 1e-9 or not .5/z - 1e-9 <= y <= 1-.5/z + 1e-9:
        raise ValueError("Crop leaves an uncovered edge or uses invalid zoom")
    return z, (.5-x)*z*width, (.5-y)*z*height


def validate_plan(plan, project=None, check_files=True):
    fps = finite(plan.get("fps", 30), "fps")
    duration = finite(plan["duration"], "duration")
    if fps <= 0 or duration <= 0:
        raise ValueError("Duration and fps must be positive")
    for key in ("width", "height"):
        if not isinstance(plan[key], int) or plan[key] <= 0:
            raise ValueError(f"{key} must be a positive integer")
    if plan.get("subtitles") or plan.get("cards"):
        raise ValueError("This pipeline implements no captions or cards")
    if plan.get("original_audio") not in ("discarded", "discard_all"):
        raise ValueError("Original source audio must be discarded")
    shots = plan.get("shots", [])
    if not shots:
        raise ValueError("No shots")
    cursor, identities, ids = 0., set(), set()
    for shot in shots:
        ident = str(shot["id"])
        source = str(shot.get("source", ident)).replace("\\", "/").casefold()
        if ident in ids or source in identities:
            raise ValueError("A source may appear only once in a film")
        ids.add(ident); identities.add(source)
        at, end = finite(shot["at"], "at"), finite(shot["end"], "end")
        speed = finite(shot.get("speed", 1), "speed")
        src = finite(shot["in"], "source in")
        src_end = finite(shot["source_out"], "source out")
        if abs(at-cursor) > 1e-6 or end <= at or src < 0 or not .1 <= speed <= 100:
            raise ValueError(f"Invalid or gapped shot {ident}")
        if abs((end-at)*fps-round((end-at)*fps)) > 1e-5:
            raise ValueError("Shot length must be a whole number of output frames")
        freeze = finite(shot.get("freeze_tail_seconds", 0), "freeze tail")
        if freeze < 0 or freeze >= end-at or (freeze and shot is not shots[-1]):
            raise ValueError("Only a terminal shot may have a bounded intentional freeze tail")
        if abs(src+(end-at-freeze)*speed-src_end) > 1e-5:
            raise ValueError("Source trim does not match speed and output duration")
        crop_parameters(shot.get("crop", {}), plan["width"], plan["height"])
        transition = shot.get("incoming", {"kind": "cut", "seconds": 0})
        seconds = finite(transition.get("seconds", 0), "transition")
        if transition["kind"] not in ("cut", "soft-wipe") or not 0 <= seconds < end-at:
            raise ValueError("Invalid transition")
        if transition["kind"] == "cut" and seconds != 0:
            raise ValueError("Hard cut must have zero transition duration")
        if transition.get("direction", "bottom") not in ("top", "bottom", "left", "right", "down", "up"):
            raise ValueError("Invalid wipe direction")
        if project:
            asset = safe_media_path(project, "assets/" + shot["asset"])
            if check_files and not asset.is_file():
                raise FileNotFoundError(asset)
            if freeze:
                still = safe_media_path(project, "assets/" + shot["freeze_asset"])
                if check_files and not still.is_file():
                    raise FileNotFoundError(still)
        cursor = end
    if abs(cursor-duration) > 1e-6:
        raise ValueError("Last shot does not end at the planned duration")
    return {"duration": duration, "frames": round(duration*fps), "source_count": len(shots)}


def render_html(plan, project=None, check_files=True):
    validate_plan(plan, project, check_files)
    width, height = plan["width"], plan["height"]
    styles = ['@property --edge {syntax:"<percentage>";inherits:false;initial-value:0%;}',
              '@keyframes reveal{from{--edge:0%}to{--edge:110%}}']
    tracks = []
    for i, shot in enumerate(plan["shots"]):
        nxt = plan["shots"][i+1] if i+1 < len(plan["shots"]) else None
        extension = nxt.get("incoming", {}).get("seconds", 0) if nxt else 0
        z, tx, ty = crop_parameters(shot.get("crop", {}), width, height)
        styles.append(f'@keyframes framing{i}' + '{from,to{scale:' + str(z) + ';translate:' + f'{tx}px {ty}px' + '}}')
        style = f'width:{width}px;height:{height}px;object-fit:cover;animation:framing{i} {shot["end"]-shot["at"]+extension}s linear both'
        incoming = shot.get("incoming", {})
        if incoming.get("kind") == "soft-wipe":
            direction = {"down": "bottom", "up": "top"}.get(incoming.get("direction"), incoming.get("direction", "bottom"))
            style += f',reveal {incoming["seconds"]}s ease-out both;mask-image:linear-gradient(to {direction},#000 calc(var(--edge) - 5%),transparent var(--edge))'
        # Floor the start at milliseconds: rounding up once caused a black output frame.
        at = math.floor((shot["at"]+1e-8)*1000)/1000
        end = shot["source_out"] + (extension + shot["at"]-at)*shot.get("speed", 1)
        source_duration = shot.get("source_duration")
        if source_duration is not None and end > float(source_duration) + 1e-7:
            raise ValueError("Transition exceeds available source duration")
        src = html.escape(f'assets/{shot["asset"]}#t={shot["in"]:.9f},{end:.9f}', quote=True)
        ident = html.escape(f's{i+1:02d}-{shot["id"]}', quote=True)
        tracks.append(f'<section><video id="{ident}" src="{src}" at="{at:.9f}" speed="{shot.get("speed", 1)}" muted volume="0" style="{style}"></video></section>')
        freeze = shot.get("freeze_tail_seconds", 0)
        if freeze:
            still = html.escape(f'assets/{shot["freeze_asset"]}#t=0,{freeze:.9f}', quote=True)
            hold_at = shot['end'] - freeze
            # Same transform and source frame: a declared editorial freeze, not missing media.
            tracks[-1] = tracks[-1].replace('</section>',
                f'<img id="{ident}-hold" src="{still}" at="{hold_at:.9f}" style="{style}"></section>')
    audio = []
    for i, item in enumerate(plan.get("audio_tracks", [])):
        if project:
            path = safe_media_path(project, item["src"])
            if check_files and not path.is_file():
                raise FileNotFoundError(path)
        at = finite(item.get("at", 0), "audio at")
        volume = finite(item.get("volume", 1), "audio volume")
        if at < 0 or volume < 0:
            raise ValueError("Negative audio placement or volume")
        src = html.escape(item["src"], quote=True)
        audio.append(f'<section><audio id="audio-{i}" src="{src}" at="{at}" volume="{volume}"></audio></section>')
    return ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width={width},height={height}"><style>' + ''.join(styles)
            + '</style></head><body>' + ''.join(reversed(tracks)) + ''.join(audio) + '</body></html>')


def write_timeline(plan_file, output=None):
    plan_file = Path(plan_file)
    target = Path(output) if output else plan_file.parent / "film.html"
    if target.exists():
        old = target.read_text(encoding="utf8")
        if any(mark in old for mark in (" locked", " disabled", " overrides=")):
            raise ValueError("Timeline has user edits; inspect before overwriting")
    result = render_html(read_json(plan_file), plan_file.parent)
    target.write_text(result, encoding="utf8")
    return target
