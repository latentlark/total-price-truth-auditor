# Browser image: Chromium plus Xvfb. Some booking engines show a bot challenge to headless
# browsers, so the Actor runs headed Google Chrome on a virtual display (see start.sh).
FROM apify/actor-python-playwright:3.13-1.65.0
USER root
RUN apt-get update \
    && apt-get install -y --no-install-recommends xvfb wget ca-certificates \
    && wget -q -O /tmp/chrome.deb https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb \
    && apt-get install -y --no-install-recommends /tmp/chrome.deb \
    && rm -f /tmp/chrome.deb \
    && rm -rf /var/lib/apt/lists/*
USER myuser
COPY --chown=myuser:myuser requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY --chown=myuser:myuser . ./
RUN chmod +x ./start.sh && python3 -m compileall -q src/
CMD ["bash", "./start.sh"]
