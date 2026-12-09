"""Turns AWS architecture diagrams into TypeScript CDK projects.

The reader finds the services and arrows, with an icon check between
passes. The writer builds and checks a stack from that reading. The
pipeline runs both stages and saves the outcome so the app can reopen it.
"""
