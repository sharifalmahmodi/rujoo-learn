#!/usr/bin/env python3
"""Download the ASSISTments 2009-2010 skill-builder file used for training.

The dataset is free to use; cite the ASSISTments data page:
https://sites.google.com/site/assistmentsdata/home/2009-2010-assistment-data
This script fetches a public mirror of the same corrected/collapsed file.
"""
import sys
import urllib.request

URL = ("https://huggingface.co/datasets/Abdelrahman234013/assist2009-akt/"
       "resolve/main/skill_builder_data_corrected_collapsed.csv")

if __name__ == "__main__":
    dest = sys.argv[1] if len(sys.argv) > 1 else "skill_builder_data_corrected_collapsed.csv"
    print(f"Downloading {URL} -> {dest}")
    urllib.request.urlretrieve(URL, dest)
    print("Done. Now run: python scripts/train.py", dest)
