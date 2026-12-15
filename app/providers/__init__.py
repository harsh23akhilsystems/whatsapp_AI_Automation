"""Optional outside services, each behind a small interface. All are OFF until configured in .env:
  stt     speech-to-text for voice notes      (STT_PROVIDER)
  notify  SMS / e-mail when WhatsApp fails    (SMS_PROVIDER, EMAIL_PROVIDER)
Nothing here sends data anywhere unless a provider is configured on purpose."""
