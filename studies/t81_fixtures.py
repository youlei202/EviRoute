"""Six synthetic T8.1 inputs, fixed independently of any query generator.

Question: will a single change leave exactly one output per roster member?
Use the full bag of output keys. A roster entry absent in the output counts
as zero. Each input has one immutable snapshot, integer columns, a complete
roster and independent equality joins from the driving rows. Branch rows
may repeat, and the roster key need not identify a driving row. The direct
and decomposed queries must preserve all duplicates.

Counterexamples fixed before execution:
* A/B share the original output and all matches of the anomalous order.
  Checking just that order cannot establish whether a LEFT to INNER edit
  loses the other order.
* C/D share the original output and all per-branch existence bits. Only
  one supports changing the first INNER to an existence check. E renames
  and decomposes C to check invariance under equivalent SQL.
* F has multiple lines per shipment. A local restoration can add copies
  to a different, previously correct shipment. Branch counts therefore
  have to be combined per driving row before summing by shipment.

The comments give hand-derived checks for an independent reviewer. cases()
exposes only the input materials, with no candidate locations or labels.
"""


def _orders(name, second_sku):
    return {
        "name": name,
        "setup": f"""
            CREATE TABLE expected_orders(order_id INTEGER PRIMARY KEY);
            INSERT INTO expected_orders VALUES (10), (20);
            CREATE TABLE order_lines(line_id INTEGER, order_id INTEGER, sku INTEGER);
            INSERT INTO order_lines VALUES (1,10,501), (2,10,502), (3,20,503);
            CREATE TABLE inventory(sku INTEGER);
            INSERT INTO inventory VALUES (501), ({second_sku});
        """,
        "sql": """SELECT l.order_id
                  FROM order_lines AS l
                  LEFT JOIN inventory AS s ON l.sku = s.sku""",
        "views": {},
        "roster": "expected_orders",
        "key": "order_id",
    }


def _bookings(name, plan_code, site_code):
    return {
        "name": name,
        "setup": f"""
            CREATE TABLE manifest(booking_id INTEGER PRIMARY KEY);
            INSERT INTO manifest VALUES (11), (12);
            CREATE TABLE bookings(booking_id INTEGER, plan_id INTEGER, site_id INTEGER);
            INSERT INTO bookings VALUES (11,71,81), (12,72,82);
            CREATE TABLE rates(plan_code INTEGER);
            INSERT INTO rates VALUES (71), (72), ({plan_code});
            CREATE TABLE offices(site_code INTEGER);
            INSERT INTO offices VALUES (81), (82), ({site_code});
        """,
        "sql": """SELECT b.booking_id
                  FROM bookings AS b
                  INNER JOIN rates AS r ON b.plan_id = r.plan_code
                  INNER JOIN offices AS o ON b.site_id = o.site_code""",
        "views": {},
        "roster": "manifest",
        "key": "booking_id",
    }


def _decomposed():
    return {
        "name": "E",
        "setup": """
            CREATE TABLE expected_trips(trip_id INTEGER PRIMARY KEY);
            INSERT INTO expected_trips VALUES (11), (12);
            CREATE TABLE tickets(ticket_id INTEGER, fare_id INTEGER, depot_id INTEGER);
            INSERT INTO tickets VALUES (11,71,81), (12,72,82);
            CREATE TABLE prices(fare_code INTEGER);
            INSERT INTO prices VALUES (71), (72), (71);
            CREATE TABLE depots(depot_code INTEGER);
            INSERT INTO depots VALUES (81), (82), (89);
        """,
        "sql": """SELECT p.ref_id AS trip_id
                  FROM priced AS p
                  INNER JOIN branches AS h ON p.location_id = h.branch_id""",
        "views": {
            "journeys": """SELECT t.ticket_id AS journey_id, t.fare_id AS tariff_id,
                                  t.depot_id AS station_id
                           FROM tickets AS t""",
            "priced": """SELECT j.journey_id AS ref_id, j.station_id AS location_id
                         FROM journeys AS j
                         INNER JOIN prices AS c ON j.tariff_id = c.fare_code""",
            "branches": """SELECT d.depot_code AS branch_id FROM depots AS d""",
        },
        "roster": "expected_trips",
        "key": "trip_id",
    }


def _shipments():
    return {
        "name": "F",
        "setup": """
            CREATE TABLE expected_shipments(shipment_id INTEGER PRIMARY KEY);
            INSERT INTO expected_shipments VALUES (41), (42), (43), (44), (45);
            CREATE TABLE parcels(shipment_id INTEGER, item_id INTEGER, lane_id INTEGER);
            INSERT INTO parcels VALUES (41,1,21), (41,2,22), (42,3,23),
                                       (43,4,24), (44,5,25), (45,6,26);
            CREATE TABLE approvals(item_code INTEGER);
            INSERT INTO approvals VALUES (2), (4), (4), (5), (6);
            CREATE TABLE routes(lane_code INTEGER);
            INSERT INTO routes VALUES (21), (21), (23), (25), (25), (26);
        """,
        "sql": """SELECT p.shipment_id
                  FROM parcels AS p
                  INNER JOIN approvals AS a ON p.item_id = a.item_code
                  LEFT JOIN routes AS r ON p.lane_id = r.lane_code""",
        "views": {},
        "roster": "expected_shipments",
        "key": "shipment_id",
    }


def cases() -> list[dict]:
    """Return fresh inputs. Count vectors below follow ascending roster keys."""
    return [
        # A/B old (2,1). INNER retains only SKU 501 for order 10 in both.
        # For 20, SKU 503 survives in A only. New A (1,1), B (1,0).
        _orders("A", 503),
        _orders("B", 504),
        # C/D old (2,1). EXISTS on rates gives C (1,1), D (2,1).
        # EXISTS on offices gives the opposite. Codes 79 and 89 are unused.
        _bookings("C", 71, 89),
        _bookings("D", 79, 81),
        # Same as C. EXISTS on prices should yield (1,1).
        _decomposed(),
        # F old (1,0,2,2,1). LEFT approvals gives (3,1,2,2,1).
        # EXISTS approvals gives (1,0,1,2,1). INNER routes gives (0,0,0,2,1).
        _shipments(),
    ]
