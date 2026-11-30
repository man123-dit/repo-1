"""Citizen-initiated services on WhatsApp ("Citizen Services" tab).

A separate module from the proactive journeys: it has its own conversation state, message log,
applications and officer queue, and only reads and writes the shared e-Seba data. Nothing in the
proactive bot (app/bot, app/api/simulator.py) is used for routing or changed.

  catalog.py       service categories, services, forms and documents
  models.py        conversation, messages, applications, uploaded documents, history
  bot.py           the conversation: welcome, registration, service lists, status
  applications.py  application form, submission, officer actions, receipt and certificate
  routes.py        chat page, officer pages and file downloads
"""
