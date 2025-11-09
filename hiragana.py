import streamlit as st
from indic_transliteration import sanscript
from indic_transliteration.sanscript import transliterate
from unidecode import unidecode
import romkan2  # using romkan2 as conversion library

import os
import io
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Tuple, List

# -----------------------
# Helper transliteration functions
# -----------------------

def itrans_to_hk(text: str) -> str:
    """Convert ITRANS → Harvard-Kyoto ASCII using indic_transliteration."""
    try:
        return transliterate(text, sanscript.ITRANS, sanscript.HK)
    except Exception:
        return text

def normalize_hk_to_romaji(hk: str) -> str:
    """
    Heuristic normalization from HK ASCII → romaji-style string acceptable to romkan2.to_hiragana().
    """
    s = hk.strip()
    # Replace or remove markers that don’t map well to Japanese phonetics
    repls = [
        ("M", "m"),   # anusvāra approx
        ("H", ""),    # visarga removal
        (".r", "r"),  (".n", "n"),
        (".t", "t"),  (".d", "d"),
        ("|", " "),   (",", " "), (";", " "),
    ]
    for a, b in repls:
        s = s.replace(a, b)
    s = unidecode(s)
    s = " ".join(s.split())
    return s.lower()

def romaji_to_hiragana(romaji: str) -> str:
    """
    Use romkan2 to convert romaji → hiragana.
    """
    try:
        # splitting on whitespace to preserve words
        words = romaji.split()
        hira_words = [romkan2.to_hiragana(w) for w in words]
        return " ".join(hira_words)
    except Exception as e:
        # fallback for errors
        return "{ERR:" + romaji + "}"

def convert_text_itrans_to_hiragana(text: str) -> Tuple[str, List[str]]:
    """
    Process a block of text: convert each line, return converted block + list of warnings.
    """
    warnings: List[str] = []
    out_lines: List[str] = []
    for idx, line in enumerate(text.splitlines()):
        if not line.strip():
            out_lines.append("")
            continue
        hk = itrans_to_hk(line)
        romaji = normalize_hk_to_romaji(hk)
        hira = romaji_to_hiragana(romaji)
        if "{" in hira and "ERR" in hira:
            warnings.append(f"Line {idx+1}: uncertain conversion: '{line[:60]}' -> '{romaji[:60]}'")
        out_lines.append(hira)
    return "\n".join(out_lines), warnings

# -----------------------
# Streamlit UI
# -----------------------

st.set_page_config(page_title="ITRANS → Japanese Hiragana (romkan2)", layout="wide")
st.title("ITRANS → Japanese Hiragana (using romkan2) — Batch Converter")

st.markdown("""
This app does a best-effort phonetic conversion from ITRANS → Japanese **Hiragana** using romkan2.
**Important:** This is not semantic translation — it converts approximate sounds only.
""")

st.sidebar.header("Input options")
input_mode = st.sidebar.radio("How will you provide the files?", ("Upload .txt files", "Server-side folder path (fast)"))

uploaded_files = None
server_folder = None

if input_mode == "Upload .txt files":
    uploaded_files = st.file_uploader("Choose .txt files (multiple allowed)", accept_multiple_files=True, type="txt")
else:
    server_folder = st.text_input("Absolute folder path on server", value="/path/to/itrans_txts")

max_workers = st.sidebar.number_input("Max worker threads", min_value=1, max_value=32, value=8, help="Number of threads for parallel processing")

if st.button("Start conversion"):
    files_to_process: List[Tuple[str, str]] = []
    if input_mode == "Upload .txt files":
        if not uploaded_files or len(uploaded_files) == 0:
            st.error("No files uploaded. Please upload some .txt files.")
            st.stop()
        for f in uploaded_files:
            try:
                content = f.read().decode("utf-8")
            except Exception:
                content = f.read().decode("latin-1", errors="ignore")
            files_to_process.append((f.name, content))
    else:
        if not server_folder:
            st.error("Please provide a folder path.")
            st.stop()
        p = Path(server_folder)
        if not p.exists() or not p.is_dir():
            st.error("Folder not found or not a directory.")
            st.stop()
        txt_files = sorted(p.glob("*.txt"))
        if not txt_files:
            st.error("No .txt files found in folder.")
            st.stop()
        for fp in txt_files:
            try:
                text = fp.read_text(encoding="utf-8")
            except Exception:
                text = fp.read_text(encoding="latin-1", errors="ignore")
            files_to_process.append((fp.name, text))

    total = len(files_to_process)
    st.info(f"Processing {total} files using {max_workers} threads...")
    progress_bar = st.progress(0)
    status_text = st.empty()

    results: List[Tuple[str, str]] = []
    warnings_overall: dict = {}

    def worker(file_tuple):
        name, content = file_tuple
        converted, warns = convert_text_itrans_to_hiragana(content)
        return name, converted, warns

    with ThreadPoolExecutor(max_workers=int(max_workers)) as executor:
        futures = { executor.submit(worker, ft): ft[0] for ft in files_to_process }
        done = 0
        for fut in as_completed(futures):
            fname = futures[fut]
            try:
                name, conv_text, warns = fut.result()
                results.append((name, conv_text))
                if warns:
                    warnings_overall[name] = warns
            except Exception as e:
                results.append((fname, f"[ERROR processing file: {e}]"))
                warnings_overall[fname] = [f"Exception: {e}"]
            done += 1
            progress_bar.progress(done / total)
            status_text.text(f"Processed {done}/{total} files")

    # Create ZIP of results
    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in results:
            out_name = Path(name).stem + "_hiragana.txt"
            zf.writestr(out_name, content)
        if warnings_overall:
            warn_lines: List[str] = []
            for fn, wl in warnings_overall.items():
                warn_lines.append(f"== {fn} ==")
                warn_lines.extend(wl)
                warn_lines.append("")
            zf.writestr("conversion_warnings.txt", "\n".join(warn_lines))
    zip_buffer.seek(0)

    st.success("Conversion finished — download the ZIP below.")
    st.download_button("Download converted files (.zip)", data=zip_buffer.getvalue(), file_name="itrans_to_hiragana_results.zip", mime="application/zip")

    if warnings_overall:
        st.warning(f"There were warnings for {len(warnings_overall)} files. See conversion_warnings.txt inside the ZIP.")
    else:
        st.info("No warnings (all lines converted without flagged issues).")
