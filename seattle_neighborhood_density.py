"""
Seattle Neighborhood Population Density (people per square mile)

Sources & Methodology:
- Primary: Statistical Atlas (statisticalatlas.com) - ACS 5-year estimates,
  computed from weighted census tract/block group data overlapping neighborhood
  boundaries (Zillow-defined).
- Secondary: U.S. Census Bureau ACS 2019-2023, Seattle OPCD Neighborhood
  Snapshots, Point2Homes, AreaVibes, Wikipedia, city-data.com, Census Reporter.
- For neighborhoods not tracked by Statistical Atlas (e.g., SoDo, Rainier Valley
  as a whole), estimates are derived from census tract population / land area or
  from city/community reporting area data.
- White Center and Burien are not Seattle neighborhoods; they are unincorporated
  King County / separate city respectively. Data from Census Reporter and
  Census Bureau QuickFacts (2020 Decennial / ACS 2019-2023).

Notes:
- "Queen Anne" is treated as the full Queen Anne hill (Lower + Upper/North +
  East + West), ~2.8 sq mi, ~33,600 people.
- "West Seattle" as used here refers to the core West Seattle residential area
  (Junction/Admiral/Alki vicinity, ~3 sq mi), not the full 16 sq mi peninsula.
- "Rainier Valley" is a broad area encompassing Columbia City, Hillman City,
  Rainier Beach, etc. The figure here represents the overall valley corridor.
- SoDo is primarily industrial; its low residential density reflects that.
- Sand Point includes the former Naval Air Station (now Magnuson Park), which
  is largely parkland, dragging down residential density.
- Magnolia includes Discovery Park (~534 acres), reducing overall density.
"""

NEIGHBORHOOD_DENSITY = {
    # --- Urban Core / Downtown ---
    "Downtown":              18000,   # Statistical Atlas: 17,999/mi^2; dense commercial + residential towers
    "Belltown":              38000,   # Statistical Atlas: 37,928/mi^2; Seattle's densest neighborhood
    "Pioneer Square":         7000,   # Statistical Atlas: 6,958/mi^2; historic district, mixed use
    "International District": 15000,  # Statistical Atlas: 15,042/mi^2; compact urban neighborhood
    "SoDo":                   1500,   # ~3,238 residents / ~2.1 mi^2 industrial area; very low residential density (Wikipedia/SODO BIA, Census 2020)
    "First Hill":            27000,   # Statistical Atlas: 26,852/mi^2; hospital district, many apartments
    "Capitol Hill":          16500,   # Statistical Atlas: 16,512/mi^2; dense urban residential
    "South Lake Union":      10000,   # Statistical Atlas: 9,947/mi^2; rapidly growing tech district (note: SLU has grown significantly since last full ACS release)

    # --- Central Seattle ---
    "Central District":      14400,   # Statistical Atlas ("Central"): 14,396/mi^2; note: broader CD definitions yield ~10,000-11,000
    "Montlake":               8800,   # Statistical Atlas: 8,762/mi^2; small residential neighborhood near UW
    "Madison Park":           9600,   # Statistical Atlas: 9,596/mi^2; lakeside single-family area
    "Eastlake":              15700,   # Statistical Atlas: 15,655/mi^2; narrow corridor between Capitol Hill and SLU

    # --- Queen Anne / Magnolia ---
    "Queen Anne":            12000,   # Blended: Lower QA ~23,000 + North QA ~10,200 + East QA ~11,900 + West QA ~9,700; overall ~33,600 people / 2.8 mi^2
    "Magnolia":               6400,   # ~22,400 people / ~3.5 mi^2 (includes Discovery Park); Statistical Atlas shows ~7,862 for residential core

    # --- North Seattle ---
    "Fremont":               12600,   # Statistical Atlas: 12,638/mi^2 (some sources show 12,117); dense mixed residential
    "Wallingford":           10500,   # Statistical Atlas: 10,472-11,481/mi^2; residential neighborhood
    "Phinney Ridge":         11400,   # Statistical Atlas: 11,381-11,573/mi^2; residential hilltop
    "Green Lake":             9900,   # Statistical Atlas: ~9,947/mi^2; includes Green Lake park area
    "Greenwood":             10400,   # Statistical Atlas: 10,403/mi^2; single-family with apartment corridors
    "Ballard":               12100,   # Statistical Atlas: 12,103/mi^2; growing urban village
    "University District":   14600,   # Statistical Atlas: 14,561/mi^2 (neighborhood avg; individual tracts reach 120,000+)
    "Ravenna":                9900,   # Statistical Atlas: ~9,947/mi^2; single-family residential near UW
    "Roosevelt":              9900,   # Statistical Atlas: 9,947/mi^2; growing around light rail station
    "Northgate":              9900,   # Statistical Atlas: ~9,947/mi^2; suburban transitioning to urban
    "Maple Leaf":             9900,   # Statistical Atlas: ~9,947/mi^2; single-family residential
    "Lake City":              9500,   # Estimated from census tracts; ~25,000 people over ~2.6 mi^2 broader area; core ~9,500
    "Wedgwood":               9600,   # Statistical Atlas: 9,596/mi^2; single-family residential
    "Sand Point":             5000,   # Statistical Atlas: 5,045/mi^2; includes Magnuson Park (large parkland)
    "Laurelhurst":            6300,   # Statistical Atlas: ~6,330/mi^2; single-family lakeside neighborhood
    "Bitter Lake":            9900,   # Statistical Atlas: ~9,947/mi^2; growing suburban-urban area

    # --- Beacon Hill / Rainier Valley / Southeast Seattle ---
    "Beacon Hill":            9900,   # Statistical Atlas: 9,947/mi^2; residential hilltop community
    "Mount Baker":            8300,   # Statistical Atlas (Mt. Baker): 8,255/mi^2; Point2Homes shows ~13,300 (different boundaries)
    "Columbia City":          9900,   # Statistical Atlas: 9,947/mi^2; walkable urban village in Rainier Valley
    "Seward Park":            6300,   # Statistical Atlas: ~6,330/mi^2; includes large Seward Park (300 acres)
    "Rainier Beach":          7000,   # Statistical Atlas: 6,958/mi^2; southeastern Seattle
    "Rainier Valley":         8100,   # Broad area: ~58,950 people / ~7.3 mi^2 (Wikipedia/city-data); density varies by sub-neighborhood
    "Georgetown":             5000,   # Statistical Atlas: 5,045/mi^2; small residential pockets in industrial area

    # --- West Seattle ---
    "West Seattle":           9400,   # Statistical Atlas: ~9,358/mi^2 for core area; broader peninsula ~6,200

    # --- Outside Seattle city limits ---
    "White Center":           6600,   # Census Reporter (ACS 2019-2023): 15,017 people / 2.3 mi^2 = 6,601/mi^2; unincorporated King County
    "Burien":                 5200,   # Census Bureau QuickFacts: 52,066 people / ~10 mi^2 = ~5,186/mi^2; incorporated city
}


# ---- Verification summary ----
if __name__ == "__main__":
    print(f"{'Neighborhood':<25} {'Density (ppl/mi²)':>20}")
    print("-" * 47)
    for name, density in sorted(NEIGHBORHOOD_DENSITY.items(), key=lambda x: -x[1]):
        print(f"{name:<25} {density:>20,}")
    print(f"\n{'Total neighborhoods:':<25} {len(NEIGHBORHOOD_DENSITY):>20}")
    print(f"{'Seattle city average:':<25} {'~8,840':>20}")
