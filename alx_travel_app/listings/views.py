from django.shortcuts import render
from rest_framework import viewsets
from .models import Listing, Booking, Payment
from .serializers import ListingSerializer, BookingSerializer
import requests
from django.conf import settings
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view
from rest_framework.response import Response
from rest_framework import status
from .models import Payment
from .models import Booking  # Assuming you have a Booking model
import uuid


class ListingViewSet(viewsets.ModelViewSet):
    queryset = Listing.objects.all()
    serializer_class = ListingSerializer

class BookingViewSet(viewsets.ModelViewSet):
    queryset = Booking.objects.all()
    serializer_class = BookingSerializer

def perform_create(self, serializer):
    booking = serializer.save()
    # Trigger async email task
    send_booking_confirmation_email.delay(
        booking_id=booking.id,
        customer_email=booking.customer.email
    )

# -----------------------------
# Initiate Payment
# -----------------------------
@api_view(['POST'])
def initiate_payment(request, booking_id):
    booking = get_object_or_404(Booking, id=booking_id)
    amount = booking.total_amount  # Or booking.price
    user = request.user

    # Generate unique booking reference
    booking_ref = str(uuid.uuid4())

    # Create payment record with Pending status
    payment = Payment.objects.create(
        user=user,
        booking_reference=booking_ref,
        amount=amount,
        status="Pending"
    )

    # Prepare payload for Chapa
    payload = {
        "amount": float(amount),
        "currency": "ETB",
        "tx_ref": booking_ref,
        "email": user.email,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "callback_url": f"{request.build_absolute_uri('/listings/verify-payment/')}"
    }

    headers = {
        "Authorization": f"Bearer {settings.CHAPA_SECRET_KEY}",
        "Content-Type": "application/json"
    }

    response = requests.post(f"{settings.CHAPA_BASE_URL}/transaction/initialize", json=payload, headers=headers)
    data = response.json()

    if response.status_code == 200 and data.get("status") == "success":
        payment.transaction_id = data["data"]["id"]
        payment.save()
        return Response({"payment_link": data["data"]["checkout_url"]})
    else:
        payment.status = "Failed"
        payment.save()
        return Response({"error": data.get("message", "Payment initiation failed")}, status=status.HTTP_400_BAD_REQUEST)


# -----------------------------
# Verify Payment
# -----------------------------
@api_view(['GET'])
def verify_payment(request):
    tx_ref = request.GET.get("tx_ref")
    payment = get_object_or_404(Payment, booking_reference=tx_ref)

    headers = {
        "Authorization": f"Bearer {settings.CHAPA_SECRET_KEY}"
    }

    response = requests.get(f"{settings.CHAPA_BASE_URL}/transaction/verify/{payment.transaction_id}", headers=headers)
    data = response.json()

    if response.status_code == 200 and data.get("status") == "success":
        if data["data"]["status"] == "successful":
            payment.status = "Completed"
            payment.save()
            # TODO: trigger email confirmation via Celery
            return Response({"message": "Payment completed successfully"})
        else:
            payment.status = "Failed"
            payment.save()
            return Response({"message": "Payment failed"})
    else:
        return Response({"error": data.get("message", "Payment verification failed")}, status=status.HTTP_400_BAD_REQUEST)
