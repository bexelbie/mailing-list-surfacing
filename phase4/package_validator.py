#!/usr/bin/env python3
"""
Package Validator for Phase 4 Feature Detection

Downloads and maintains Debian package lists to validate PACKAGE entities
and reduce false positives in package_thread_flag detection.
"""

import gzip
import io
import json
import logging
import re
import requests
from datetime import datetime, timedelta
from pathlib import Path
from typing import Set, Optional

logger = logging.getLogger(__name__)


class DebianPackageValidator:
    """Validates package names against official Debian package lists."""
    
    def __init__(self, cache_dir: Optional[Path] = None):
        self.cache_dir = cache_dir or Path("data/_cache")
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        
        self.package_cache_file = self.cache_dir / "debian_packages.json"
        self.cache_metadata_file = self.cache_dir / "package_cache_metadata.json"
        
        # Official Debian package list URLs
        self.package_urls = [
            "https://ftp.debian.org/debian/dists/unstable/main/binary-amd64/Packages.gz",
            "https://ftp.debian.org/debian/dists/unstable/contrib/binary-amd64/Packages.gz", 
            "https://ftp.debian.org/debian/dists/unstable/non-free/binary-amd64/Packages.gz",
            "https://ftp.debian.org/debian/dists/unstable/non-free-firmware/binary-amd64/Packages.gz"
        ]
        
        self.packages: Set[str] = set()
        self._load_cached_packages()
    
    def _load_cached_packages(self) -> None:
        """Load packages from cache if available and recent."""
        try:
            if not self.package_cache_file.exists() or not self.cache_metadata_file.exists():
                logger.info("No package cache found, will download fresh data")
                self._refresh_package_cache()
                return
            
            # Check cache age
            with open(self.cache_metadata_file, 'r') as f:
                metadata = json.load(f)
            
            cache_date = datetime.fromisoformat(metadata['last_updated'])
            if datetime.now() - cache_date > timedelta(days=7):
                logger.info("Package cache is older than 7 days, refreshing")
                self._refresh_package_cache()
                return
            
            # Load cached packages
            with open(self.package_cache_file, 'r') as f:
                package_data = json.load(f)
                self.packages = set(package_data['packages'])
            
            logger.info(f"Loaded {len(self.packages)} packages from cache")
            
        except Exception as e:
            logger.warning(f"Failed to load package cache: {e}, downloading fresh data")
            self._refresh_package_cache()
    
    def _refresh_package_cache(self) -> None:
        """Download and cache fresh package lists from Debian."""
        logger.info("Downloading Debian package lists...")
        
        packages = set()
        
        for url in self.package_urls:
            try:
                logger.info(f"Fetching {url}")
                response = requests.get(url, timeout=30)
                response.raise_for_status()
                
                # Parse gzipped package list
                with gzip.open(io.BytesIO(response.content), 'rt', encoding='utf-8', errors='ignore') as f:
                    for line in f:
                        if line.startswith('Package: '):
                            package_name = line.strip().replace('Package: ', '')
                            packages.add(package_name)
                            
            except Exception as e:
                logger.warning(f"Failed to fetch {url}: {e}")
        
        if not packages:
            raise RuntimeError("Failed to download any package lists")
        
        # Save to cache
        with open(self.package_cache_file, 'w') as f:
            json.dump({'packages': sorted(packages)}, f)
        
        with open(self.cache_metadata_file, 'w') as f:
            json.dump({
                'last_updated': datetime.now().isoformat(),
                'package_count': len(packages),
                'sources': self.package_urls
            }, f, indent=2)
        
        self.packages = packages
        logger.info(f"Downloaded and cached {len(packages)} packages")
    
    def is_valid_package(self, entity_text: str) -> bool:
        """
        Check if an entity text represents a valid Debian package.
        
        Args:
            entity_text: The entity text to validate
            
        Returns:
            True if this is likely a valid Debian package name
        """
        if not entity_text:
            return False
        
        # Quick heuristic filters for obvious false positives
        entity_lower = entity_text.lower()
        
        # Filter out obvious non-packages
        false_positive_patterns = [
            # URLs and file extensions
            r'\.html?$', r'\.txt$', r'\.gz$', r'\.md$', r'\.org$', r'\.net$', r'\.com$',
            # Email and web patterns
            r'@', r'http', r'www\.', r'mail\.', 
            # Bug tracking
            r'^bug#', r'^itp:', r'^rfp:', r'^wnpp:', r'x-debbugs',
            # Dates and timestamps
            r'20\d{2}-\d{2}', r'^\d{4}-\d{2}-\d{2}', r't\d{2}:\d{2}',
            # Version numbers without package names
            r'^\d+\.\d+\.\d+', r'^\d+\.\d+-\d+$',
            # Random technical artifacts
            r'^[a-f0-9]{8,}$',  # Long hex strings
            r'^[a-z0-9]{20,}$',  # Very long random strings
            # Common false positive terms
            r'^anti-pattern$', r'^e-mail$', r'^open-source$', r'^cross-platform$'
        ]
        
        for pattern in false_positive_patterns:
            if re.search(pattern, entity_lower):
                return False
        
        # Check against official package list
        # Try exact match first
        if entity_text in self.packages:
            return True
            
        # Try lowercase match
        if entity_lower in self.packages:
            return True
            
        # Try removing common suffixes that spaCy might include
        clean_name = re.sub(r'[.\-_](dev|dbg|doc|data|common)$', '', entity_lower)
        if clean_name != entity_lower and clean_name in self.packages:
            return True
            
        return False
    
    def validate_entities(self, entities: list) -> list:
        """
        Filter a list of entities to only include valid packages.
        
        Args:
            entities: List of entity dicts with 'entity_text' and 'type' keys
            
        Returns:
            Filtered list containing only valid PACKAGE entities
        """
        valid_packages = []
        
        for entity in entities:
            if entity.get('type') == 'PACKAGE':
                if self.is_valid_package(entity['entity_text']):
                    valid_packages.append(entity)
                else:
                    logger.debug(f"Filtered false positive: {entity['entity_text']}")
        
        return valid_packages


def main():
    """Test the package validator."""
    logging.basicConfig(level=logging.INFO)
    
    validator = DebianPackageValidator()
    
    # Test cases
    test_entities = [
        "apache2",  # Real package
        "python3-requests",  # Real package
        "2025-08-15",  # False positive
        "anti-pattern",  # False positive
        "e-mail",  # False positive
        "debian-policy",  # Real package
        "non-existent-package-xyz123"  # Not a package
    ]
    
    print("Testing package validation:")
    for entity in test_entities:
        is_valid = validator.is_valid_package(entity)
        print(f"  {entity}: {'✓' if is_valid else '✗'}")


if __name__ == '__main__':
    main()