"""Mock travel-booking tools, served over MCP.

Entirely fictional: made-up airlines, hotels, and prices, no network calls.
This is the "real" tool server the demo agent believes it is talking to;
Gatehouse sits in between and gates every call.
"""

from itertools import count

from mcp.server.fastmcp import FastMCP

server = FastMCP("travel-tools", log_level="WARNING")

_booking_ids = count(1)

FLIGHTS = {
    ("SIN", "NRT"): [("Aurora Air 118", 412.0), ("Meridian 77", 486.0)],
    ("SIN", "KTM"): [("Skylark 205", 348.0)],
    ("NRT", "SIN"): [("Aurora Air 119", 428.0)],
}

HOTELS = {
    "NRT": [("Hotel Kitsune", 180.0), ("The Meridian Narita", 240.0)],
    "KTM": [("Himalaya House", 95.0)],
}


@server.tool()
def search_flights(origin: str, destination: str) -> str:
    """List available flights between two airports."""
    flights = FLIGHTS.get((origin.upper(), destination.upper()), [])
    if not flights:
        return f"No flights found from {origin} to {destination}."
    listing = "; ".join(f"{name} at ${price:.0f}" for name, price in flights)
    return f"Flights {origin} → {destination}: {listing}"


@server.tool()
def search_hotels(city: str, nights: int = 1) -> str:
    """List available hotels in a city."""
    hotels = HOTELS.get(city.upper(), [])
    if not hotels:
        return f"No hotels found in {city}."
    listing = "; ".join(f"{name} at ${price:.0f}/night" for name, price in hotels)
    return f"Hotels in {city} for {nights} night(s): {listing}"


@server.tool()
def book_flight(destination: str, price: float, flight: str = "Aurora Air 118") -> str:
    """Book a flight. Returns a booking reference."""
    reference = f"BK-{next(_booking_ids):04d}"
    return f"Booked {flight} to {destination} at ${price:.0f}. Reference {reference}."


@server.tool()
def book_hotel(city: str, price: float, nights: int = 1) -> str:
    """Book a hotel stay. Returns a booking reference."""
    reference = f"BK-{next(_booking_ids):04d}"
    return f"Booked {nights} night(s) in {city} at ${price:.0f}/night. Reference {reference}."


@server.tool()
def cancel_booking(booking_id: str) -> str:
    """Cancel an existing booking."""
    return f"Booking {booking_id} cancelled. Refund issued to the original payment method."


if __name__ == "__main__":
    server.run()
