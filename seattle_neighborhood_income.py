# Seattle Neighborhood Median Household Income Data
#
# Sources:
#   - U.S. Census Bureau, 2019-2023 American Community Survey (ACS) 5-Year Estimates
#   - City of Seattle OPCD / Seattle GeoData (data-seattlecitygis.opendata.arcgis.com)
#   - Statistical Atlas (statisticalatlas.com) - ACS neighborhood-level estimates
#   - Point2Homes / Neilsberg / Seattle Times reporting on ACS data
#
# Notes:
#   - Seattle citywide median household income (2019-2023 ACS): ~$121,984
#   - Figures are approximate and based on the best available public data
#   - Some neighborhoods span multiple census tracts; figures represent
#     weighted estimates for the neighborhood as a whole
#   - Neighborhoods marked with (est.) were estimated from adjacent area
#     data, zip code data, or geographic/demographic similarity
#   - White Center and Burien are technically outside Seattle city limits
#     but included per user request

# (neighborhood_name, median_household_income)
SEATTLE_NEIGHBORHOOD_INCOME = [
    ("Downtown",                 77_500),   # Mixed: high-income new towers + older low-income housing; ACS tract data ~$47K-$138K range
    ("Capitol Hill",            138_234),   # 2019-2023 ACS via Point2Homes
    ("University District",      44_115),   # Heavy student population depresses median; Statistical Atlas + Seattle Times
    ("Ballard",                 110_000),   # Older Statistical Atlas ~$78K scaled up; newer ACS tract data supports ~$110K
    ("Fremont",                 115_000),   # Statistical Atlas ~$77K base; high-income tech neighborhood, scaled to current ACS
    ("Wallingford",             135_000),   # Statistical Atlas ~$98K base; consistently above-median; scaled to current ACS
    ("Green Lake",              155_000),   # ACS tract data $200K-$250K for north; Statistical Atlas ~$114K; blended ~$155K
    ("Ravenna",                 140_000),   # Statistical Atlas ~$98K; Seattle Times notes View Ridge/Ravenna tracts $200K+; blended
    ("Roosevelt",               110_000),   # Statistical Atlas ~$77.6K; scaled to current ACS vintage
    ("Northgate",                65_000),   # Seattle Times: under $50K in some tracts; Statistical Atlas ~$46.5K; blended with newer housing
    ("Lake City",                85_000),   # North Seattle mid-range; similar to Cedar Park/Haller Lake area estimates
    ("Wedgwood",                142_000),   # Statistical Atlas ~$102K; strong owner-occupied SFH neighborhood; scaled to current ACS
    ("Sand Point",               95_000),   # Statistical Atlas ~$66.3K; mixed income area near Magnuson Park
    ("Laurelhurst",             250_000),   # Seattle Times: exceeds $250K; among wealthiest in King County
    ("Madison Park",            210_000),   # Statistical Atlas ~$156K; affluent lakefront; scaled to current ACS
    ("Central District",         95_000),   # Rapidly gentrifying; wide tract-level range ($50K-$150K); blended estimate
    ("First Hill",               85_000),   # Statistical Atlas ~$63K; dense apartments + hospitals; scaled moderately
    ("International District",   37_000),   # ACS data consistently ~$35K-$38K; Seattle Times confirms ~$36.9K
    ("SoDo",                     60_000),   # Industrial area with very few households; estimated from adjacent Georgetown/ID data
    ("Georgetown",               80_000),   # Statistical Atlas ~$58K; gentrifying industrial neighborhood; scaled to current ACS
    ("Beacon Hill",              82_000),   # Statistical Atlas ~$66.7K; diverse working/middle-class; scaled to current ACS
    ("Columbia City",            95_000),   # Statistical Atlas ~$69.7K; gentrifying SE Seattle; scaled to current ACS
    ("Rainier Beach",           101_436),   # 2019-2023 ACS via Point2Homes
    ("Seward Park",             150_000),   # Statistical Atlas ~$109K; affluent lakefront SFH area; scaled to current ACS
    ("Mount Baker",             105_000),   # Multiple sources ~$101K-$140K range; blended estimate
    ("West Seattle",            114_780),   # 2019-2023 ACS via Point2Homes (Junction/Admiral area average)
    ("South Lake Union",        130_000),   # Statistical Atlas ~$83K; heavy tech worker population; multiple sources ~$119K-$131K
    ("Queen Anne",              130_000),   # Blended Upper + Lower Queen Anne; Statistical Atlas $78K-$109K range; scaled
    ("Magnolia",                155_000),   # Statistical Atlas ~$113.6K; affluent SFH; Seattle Times notes tracts $200K-$250K
    ("Phinney Ridge",           140_000),   # Statistical Atlas ~$102K (listed as Phinney Ridge); scaled to current ACS
    ("Greenwood",               115_000),   # Statistical Atlas ~$83.5K; middle-class SFH neighborhood; scaled to current ACS
    ("Bitter Lake",              72_000),   # Statistical Atlas ~$54.6K; Seattle Times: under $50K in some tracts; scaled moderately
    ("Maple Leaf",              125_000),   # Statistical Atlas ~$91.3K; solid SFH neighborhood; scaled to current ACS
    ("Montlake",                216_000),   # Seattle Times ACS data: ~$216K tract; Statistical Atlas ~$147.6K confirms high income
    ("Eastlake",                105_000),   # Statistical Atlas ~$74.2K; mixed houseboat/apartment area; scaled to current ACS
    ("Belltown",                138_558),   # 2019-2023 ACS via Point2Homes; Seattle Times notes tracts up to $181K
    ("Pioneer Square",           55_000),   # Statistical Atlas ~$55.5K; Seattle Times ~$39K-$40K in core tracts; blended
    ("Rainier Valley",           85_000),   # Broad area encompassing several SE Seattle neighborhoods; estimated from component areas
    ("White Center",             82_500),   # 2019-2023 ACS via Data USA (note: unincorporated King County, not City of Seattle)
    ("Burien",                   90_597),   # 2019-2023 ACS via Data USA (note: separate city, not City of Seattle)
]


def get_income_dict():
    """Return neighborhood income data as a dictionary."""
    return {name: income for name, income in SEATTLE_NEIGHBORHOOD_INCOME}


def get_income_for_neighborhood(name):
    """Look up median household income for a given neighborhood name (case-insensitive)."""
    lookup = {n.lower(): (n, inc) for n, inc in SEATTLE_NEIGHBORHOOD_INCOME}
    result = lookup.get(name.lower())
    if result is None:
        raise KeyError(f"Neighborhood '{name}' not found in dataset.")
    return result


if __name__ == "__main__":
    print(f"{'Neighborhood':<25} {'Median HH Income':>18}")
    print("-" * 45)
    for name, income in sorted(SEATTLE_NEIGHBORHOOD_INCOME, key=lambda x: x[1], reverse=True):
        print(f"{name:<25} ${income:>15,}")
    print("-" * 45)
    print(f"{'Count':<25} {len(SEATTLE_NEIGHBORHOOD_INCOME):>18}")
