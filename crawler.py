import re
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin, urlparse


phone_pattern = re.compile(r"\+?\d[\d\s().\-]{7,}\d")
skip_files = [".jpg", ".jpeg", ".png", ".gif", ".svg", ".zip",
              ".mp4", ".mp3", ".css", ".js", ".ico", ".webp"]


def clean_number(number):
    number = number.strip()

    if "(" in number or ")" in number:
        return None

    only_digits = ""
    for ch in number:
        if ch.isdigit():
            only_digits = only_digits + ch

    result = None

    if number.startswith("+"):
        if only_digits.startswith("91") and len(only_digits) == 12:
            result = only_digits[2:]
        else:
            return None
    elif only_digits.startswith("0091") and len(only_digits) == 14:
        result = only_digits[4:]
    elif only_digits.startswith("00"):
        return None
    elif len(only_digits) == 12 and only_digits.startswith("91"):
        result = only_digits[2:]
    elif len(only_digits) == 11 and only_digits.startswith("0"):
        result = only_digits[1:]
    elif len(only_digits) == 10:
        result = only_digits
    else:
        return None

    if len(result) != 10:
        return None

    first_digit = result[0]
    if first_digit in ["6", "7", "8", "9"]:
        return "+91" + result

    first_two = result[0:2]
    metro_codes = ["11", "22", "33", "44", "20", "40", "79", "80"]
    if first_two in metro_codes:
        return "+91" + result

    if first_digit in ["1", "2", "3", "4", "6", "7", "8"]:
        return "+91" + result

    return None


def get_phones_from_page(soup):
    numbers_found = set()

    tel_links = soup.find_all("a", href=True)
    for link in tel_links:
        href = link["href"]
        if href.lower().startswith("tel:"):
            phone = href[4:]
            cleaned = clean_number(phone)
            if cleaned:
                numbers_found.add(cleaned)

    for tag in soup.find_all("script"):
        tag.decompose()
    for tag in soup.find_all("style"):
        tag.decompose()
    for tag in soup.find_all("noscript"):
        tag.decompose()

    page_text = soup.get_text(" ")
    matches = phone_pattern.findall(page_text)
    for m in matches:
        cleaned = clean_number(m)
        if cleaned:
            numbers_found.add(cleaned)

    return numbers_found


def crawl_site(start_url, max_pages=50):
    parsed_start = urlparse(start_url)
    main_domain = parsed_start.netloc.lower()
    if main_domain.startswith("www."):
        main_domain = main_domain[4:]

    visited = []
    all_phones = set()
    to_visit = [start_url]

    while len(to_visit) > 0 and len(visited) < max_pages:
        current_url = to_visit[0]
        to_visit = to_visit[1:]

        if "#" in current_url:
            current_url = current_url.split("#")[0]
        if current_url.endswith("/"):
            current_url = current_url[:-1]

        if current_url in visited:
            continue

        parsed = urlparse(current_url)
        this_domain = parsed.netloc.lower()
        if this_domain.startswith("www."):
            this_domain = this_domain[4:]

        if this_domain != main_domain:
            continue

        skip = False
        for ext in skip_files:
            if parsed.path.lower().endswith(ext):
                skip = True
                break
        if skip:
            continue

        visited.append(current_url)
        print("  [" + str(len(visited)) + "] crawling " + current_url)

        try:
            response = requests.get(current_url, timeout=10,
                                    headers={"User-Agent": "Mozilla/5.0"})
        except:
            continue

        content_type = response.headers.get("Content-Type", "")
        if "html" not in content_type.lower():
            continue

        soup = BeautifulSoup(response.text, "html.parser")

        phones = get_phones_from_page(soup)
        for p in phones:
            all_phones.add(p)

        all_links = soup.find_all("a", href=True)
        for link in all_links:
            href = link["href"].strip()
            if href == "":
                continue
            if href.startswith("mailto:"):
                continue
            if href.startswith("tel:"):
                continue
            if href.startswith("javascript:"):
                continue
            full_url = urljoin(current_url, href)
            to_visit.append(full_url)

    final_list = list(all_phones)
    final_list.sort()
    return final_list


url = input("Enter website URL: ").strip()
if not url.startswith("http://") and not url.startswith("https://"):
    url = "https://" + url

print("\nCrawling " + url + "...\n")
numbers = crawl_site(url)
print("\nFound " + str(len(numbers)) + " unique number(s):")
print(numbers)