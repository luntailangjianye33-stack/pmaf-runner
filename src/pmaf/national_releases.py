"""Official-source checks and workbook discovery for Agreste and CZSO."""

import calendar
import csv
from io import BytesIO, TextIOWrapper
import math
from zipfile import ZipFile
from datetime import datetime
from html import unescape
from html.parser import HTMLParser
import re
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo

from .accounts import digest
from .configuration import utc_time

AGRESTE_HOSTS = {'agreste.agriculture.gouv.fr', 'www.agreste.agriculture.gouv.fr'}
CZSO_HOSTS = {'csu.gov.cz'}
AGRESTE_CALENDAR = ('https://agreste.agriculture.gouv.fr/agreste-web/statisticons/'
                    'CALENDRIER-INDIC-CONJ/listeTypeStatisticon/')
AGRESTE_ARCHIVE = 'https://www.agreste.agriculture.gouv.fr/agreste-web/'
AGRESTE_LISTING = ('https://agreste.agriculture.gouv.fr/agreste-web/disaron/!searchurl/'
                   '3ff250f3-bff8-4e29-992e-196fb31f3c78/search/')
AGRESTE_SERIES = ('https://agreste.agriculture.gouv.fr/agreste-web/download/'
                  'publication/publie/GROSANIMAUX/FDS_GROSANIMAUX.zip')
CZSO_ARCHIVE = 'https://csu.gov.cz/news_releases_archive'
NATIONAL_KINDS = {
    'reviewed_manual_agreste_workbook': AGRESTE_HOSTS,
    'reviewed_manual_czso_first_release_annex': CZSO_HOSTS,
}
FRENCH_MONTHS = ('janvier', 'fﾃｩvrier', 'mars', 'avril', 'mai', 'juin', 'juillet',
                 'aoﾃｻt', 'septembre', 'octobre', 'novembre', 'dﾃｩcembre')


def plain(raw):
    return ' '.join(unescape(re.sub(r'<[^>]+>', ' ', raw.decode('utf-8'))).split())


def public_calendar_snapshot(raw):
    """Remove transient JSF state before copying this public HTML into an archive."""
    body = raw.decode('utf-8')
    body = re.sub(r'(?:;|%3B)jsessionid(?:=|%3D)[A-Za-z0-9._-]+', '', body, flags=re.I)
    return re.sub(r'<input\b[^>]*\b(?:javax\.faces\.ViewState|javax\.faces\.ClientWindow)\b[^>]*>',
                  '', body, flags=re.I).encode('utf-8')


class Anchors(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self.anchor = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'a' and attrs.get('href'):
            self.anchor = (attrs['href'], [attrs.get('title') or ''])

    def handle_data(self, text):
        if self.anchor is not None:
            self.anchor[1].append(text)

    def handle_endtag(self, tag):
        if tag == 'a' and self.anchor is not None:
            self.links.append((self.anchor[0], ' '.join(' '.join(self.anchor[1]).split())))
            self.anchor = None


def links(raw, origin, allowed):
    parser = Anchors()
    parser.feed(raw.decode('utf-8'))
    for href, title in parser.links:
        url = urljoin(origin, href)
        parsed = urlsplit(url)
        if parsed.scheme == 'https' and parsed.hostname in allowed:
            yield url, title


def agreste_topic(target):
    return {'agreste_infos_rapides_bovins': 'Bovins',
            'agreste_infos_rapides_porcins': 'Porcins'}[target['dataset']]


def agreste_release_links(target, raw):
    year, month = map(int, target['reference_period'].split('-'))
    topic = agreste_topic(target)
    text = rf'\b{topic}\b.{{0,140}}\b{FRENCH_MONTHS[month - 1]}\b'
    # The detail page must still be reviewed for year, vintage and exact cell.
    return sorted({url for url, title in links(raw, AGRESTE_ARCHIVE, AGRESTE_HOSTS)
                   if re.fullmatch(r'/agreste-web/disaron/IraAbo' + str(year)[2:] + r'\d+/detail/?',
                                   urlsplit(url).path, re.I) and re.search(text, title, re.I)})


def agreste_listing_status(target, raw):
    parser = Anchors()
    parser.feed(raw.decode('utf-8'))
    year, month = map(int, target['reference_period'].split('-'))
    topic = agreste_topic(target)
    titles = [title for _, title in parser.links if re.search(rf'\b{topic}\.', title, re.I)]
    if any(re.search(rf'\b{FRENCH_MONTHS[month - 1]}\b(?:\s+{year})?', title, re.I)
           for title in titles):
        return 'target_release_already_listed'
    if not titles:
        return 'agreste_listing_missing_topic'
    return None


def agreste_schedule_matches(target, raw):
    expected = utc_time(target['time']['release_utc']).astimezone(ZoneInfo('Europe/Paris'))
    y, m = map(int, target['reference_period'].split('-'))
    text = plain(raw)
    rows = re.findall(r'(\d{2}/\d{2}/\d{2})\s+Animaux de boucherie\s*.\s*'
                      + agreste_topic(target) + rf'\s+Abattages en {FRENCH_MONTHS[m - 1]} {y}\b', text)
    return rows == [expected.strftime('%d/%m/%y')] and expected.strftime('%Hh%M') in text


def agreste_series_status(target, raw):
    year, month = map(int, target['reference_period'].split('-'))
    species = {'Bovins': '1.11.2', 'Porcins': '2.11'}[agreste_topic(target)]
    filename = f'FDS_GROSANIMAUX_{year}.csv'
    required = {'ANNREF', 'GEOGRAPHIE', 'N027_MOD', 'N053_MOD', 'N405_MOD', 'VALEUR'}
    with ZipFile(BytesIO(raw)) as archive:
        if archive.namelist().count(filename) != 1 or archive.getinfo(filename).file_size > 4 * 1024 * 1024:
            raise ValueError('Agreste annual file missing, ambiguous, or oversized')
        with archive.open(filename) as entry:
            reader = csv.DictReader(TextIOWrapper(entry, encoding='utf-8-sig'), delimiter=';')
            if not required <= set(reader.fieldnames or ()):
                raise ValueError('Agreste monthly series columns changed')
            periods = []
            for row in reader:
                if (row['ANNREF'], row['GEOGRAPHIE'], row['N027_MOD'], row['N405_MOD']) != (
                    str(year), 'FR', '010.15.02', species
                ):
                    continue
                period = re.fullmatch(r'0\.(0[1-9]|1[0-2])', row['N053_MOD'])
                if not period or not row['VALEUR'].strip():
                    continue
                try:
                    value = float(row['VALEUR'].replace(',', '.'))
                except ValueError:
                    continue
                if math.isfinite(value):
                    periods.append(int(period[1]))
    if any(p >= month for p in periods):
        return 'target_or_later_value_already_available'
    if not periods:
        return 'agreste_exact_series_missing'
    return None


def czso_release_url(period):
    year, month = map(int, period.split('-'))
    return f'https://csu.gov.cz/rychle-informace/producer-price-indices-{calendar.month_name[month].lower()}-{year}'


def czso_policy_matches(target, pdf, policy, expected_hash):
    expected = utc_time(target['time']['release_utc']).astimezone(ZoneInfo('Europe/Prague'))
    return (digest(pdf) == expected_hash and expected.strftime('%H:%M') == '09:00'
            and re.search(r'Calendar of News Releases at 9:00 a\.m\.', plain(policy)) is not None)


def czso_latest_announcement_matches(target, raw):
    expected = utc_time(target['time']['release_utc']).astimezone(ZoneInfo('Europe/Prague'))
    dates = re.findall(r'Next News Release:\s*(\d{1,2} [A-Za-z]+ \d{4})', plain(raw), re.I)
    return len(dates) == 1 and datetime.strptime(dates[0], '%d %B %Y').date() == expected.date()


def workbook_links(target, raw, release_url):
    kind = target['resolution']['kind']
    if kind == 'reviewed_manual_czso_first_release_annex':
        table = {'czso_011047-26_table1': 1, 'czso_011047-26_table2': 2}[target['dataset']]
        return sorted({url for url, title in links(raw, release_url, CZSO_HOSTS)
                       if re.search(rf'\bTable {table}\b', title, re.I)
                       and urlsplit(url).path.lower().endswith('.xlsx')})
    name = 'bovins' if agreste_topic(target) == 'Bovins' else 'porcins'
    article = urlsplit(release_url).path.rstrip('/').split('/')[-2]
    return sorted({url for url, _ in links(raw, release_url, AGRESTE_HOSTS)
                   if re.search(rf'/download/publication/publie/{re.escape(article)}/[^/]*{name}\.xlsx$',
                                urlsplit(url).path, re.I)})
