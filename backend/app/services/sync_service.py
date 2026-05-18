# sync_service.py
"""
Manages live WebSocket connections back to the frontend.

"""

import asyncio
import json
from typing import Dict, List, Set, Any, Optional
from datetime import datetime
import logging
import redis.asyncio as redis
from app.config import settings
from fastapi import WebSocket, WebSocketDisconnect

logger = logging.getLogger(__name__)

class ConnectionManager:
    """Manages WebSocket connections for real-time updates"""

    def __init__(self):
        self.active_connections: Dict[str, Set[WebSocket]] = {}
        self.connection_metadata: Dict[WebSocket, Dict] = {}

    async def connect(self, websocket: WebSocket, source_id: str = None):
        """Register new WebSocket connection"""
        await websocket.accept()

        if source_id:
            if source_id not in self.active_connections:
                self.active_connections[source_id] = set()
            self.active_connections[source_id].add(websocket)

        self.connection_metadata[websocket] = {
            'source_id': source_id,
            'connected_at': datetime.utcnow(),
            'last_ping': datetime.utcnow()
        }

        logger.info(f"WebSocket connected for source: {source_id}")

    def disconnect(self, websocket: WebSocket):
        """Unregister WebSocket connection"""
        metadata = self.connection_metadata.get(websocket, {})
        source_id = metadata.get('source_id')

        if source_id and source_id in self.active_connections:
            self.active_connections[source_id].discard(websocket)
            if not self.active_connections[source_id]:
                del self.active_connections[source_id]

        if websocket in self.connection_metadata:
            del self.connection_metadata[websocket]

        logger.info(f"WebSocket disconnected for source: {source_id}")

    async def send_personal_message(self, message: Dict, websocket: WebSocket):
        """Send message to specific connection"""
        try:
            await websocket.send_json(message)
        except Exception as e:
            logger.error(f"Error sending message: {e}")
            self.disconnect(websocket)

    async def broadcast(self, message: Dict, source_id: str = None):
        """Broadcast message to all or source-specific connections"""
        if source_id and source_id in self.active_connections:
            connections = self.active_connections[source_id]
        else:
            connections = [ws for conns in self.active_connections.values() for ws in conns]

        disconnected = []
        for connection in connections:
            try:
                await connection.send_json(message)
            except Exception as e:
                logger.error(f"Error broadcasting: {e}")
                disconnected.append(connection)

        # Clean up disconnected
        for conn in disconnected:
            self.disconnect(conn)

class StateSyncService:
    """
    Real-time state synchronization across system components
    """

    def __init__(self, redis_url: str = settings.REDIS_URL):
        self.redis_client: Optional[redis.Redis] = None
        self.redis_url = redis_url
        self.pubsub = None
        self.connection_manager = ConnectionManager()
        self.sync_interval = 5  # seconds
        self.cache_ttl = 300  # 5 minutes

    async def initialize(self):
        """Initialize Redis connection"""
        try:
            self.redis_client = await redis.from_url(
                self.redis_url,
                encoding="utf-8",
                decode_responses=True
            )
            self.pubsub = self.redis_client.pubsub()
            await self.pubsub.subscribe('data_updates', 'query_cache_invalidation')
            logger.info("Redis state sync initialized")
        except Exception as e:
            logger.error(f"Redis initialization error: {e}")
            self.redis_client = None

    async def close(self):
        """Close Redis connection"""
        if self.pubsub:
            await self.pubsub.unsubscribe('data_updates', 'query_cache_invalidation')
            await self.pubsub.close()
        if self.redis_client:
            await self.redis_client.close()

    async def publish_data_update(self, source_id: int, source_name: str, update_type: str, metadata: Dict = None):
        """
        Publish data update event

        Args:
            source_id: Data source ID
            source_name: Data source name
            update_type: Type of update (insert, update, delete)
            metadata: Additional metadata
        """
        if not self.redis_client:
            return

        event = {
            'type': 'data_update',
            'source_id': source_id,
            'source_name': source_name,
            'update_type': update_type,
            'timestamp': datetime.utcnow().isoformat(),
            'metadata': metadata or {}
        }

        try:
            # Publish to Redis
            await self.redis_client.publish('data_updates', json.dumps(event))

            # Broadcast via WebSocket
            await self.connection_manager.broadcast({
                'event': 'data_changed',
                'data': event
            }, source_id=str(source_id))

            # Invalidate cache
            await self.invalidate_cache(source_id)

            logger.info(f"Published data update for source {source_id}")

        except Exception as e:
            logger.error(f"Error publishing data update: {e}")

    async def invalidate_cache(self, source_id: int = None):
        """
        Invalidate cached query results

        Args:
            source_id: If provided, only invalidate cache for this source
        """
        if not self.redis_client:
            return

        try:
            if source_id:
                # Invalidate specific source
                pattern = f"query_cache:*:source_{source_id}:*"
                async for key in self.redis_client.scan_iter(match=pattern):
                    await self.redis_client.delete(key)
                logger.info(f"Cache invalidated for source {source_id}")
            else:
                # Invalidate all
                pattern = "query_cache:*"
                async for key in self.redis_client.scan_iter(match=pattern):
                    await self.redis_client.delete(key)
                logger.info("All cache invalidated")

            # Publish invalidation event
            await self.redis_client.publish('query_cache_invalidation', json.dumps({
                'source_id': source_id,
                'timestamp': datetime.utcnow().isoformat()
            }))

        except Exception as e:
            logger.error(f"Error invalidating cache: {e}")

    async def cache_query_result(self, query: str, source_ids: List[int], result: Any):
        """
        Cache query result with automatic expiration

        Args:
            query: Query string
            source_ids: List of source IDs used
            result: Query result to cache
        """
        if not self.redis_client:
            return

        try:
            cache_key = self.generate_cache_key(query, source_ids)

            # Serialize result
            serialized = json.dumps(result, default=str)

            # Store with TTL
            await self.redis_client.setex(
                cache_key,
                self.cache_ttl,
                serialized
            )

            logger.debug(f"Cached query result: {cache_key}")

        except Exception as e:
            logger.error(f"Error caching query result: {e}")

    async def get_cached_result(self, query: str, source_ids: List[int]) -> Optional[Any]:
        """
        Retrieve cached query result

        Args:
            query: Query string
            source_ids: List of source IDs

        Returns:
            Cached result or None if not found
        """
        if not self.redis_client:
            return None

        try:
            cache_key = self.generate_cache_key(query, source_ids)

            cached = await self.redis_client.get(cache_key)

            if cached:
                logger.debug(f"Cache hit: {cache_key}")
                return json.loads(cached)

            logger.debug(f"Cache miss: {cache_key}")
            return None

        except Exception as e:
            logger.error(f"Error retrieving cached result: {e}")
            return None

    def generate_cache_key(self, query: str, source_ids: List[int]) -> str:
        """Generate cache key from query and sources"""
        import hashlib

        query_hash = hashlib.md5(query.encode()).hexdigest()[:16]
        sources_str = "_".join(str(sid) for sid in sorted(source_ids))

        return f"query_cache:{query_hash}:sources_{sources_str}"

    async def listen_for_updates(self):
        """
        Listen for Redis pub/sub messages
        Run this in background task
        """
        if not self.pubsub:
            logger.warning("PubSub not initialized")
            return

        try:
            async for message in self.pubsub.listen():
                if message['type'] == 'message':
                    channel = message['channel']
                    data = json.loads(message['data'])

                    if channel == 'data_updates':
                        await self.handle_data_update(data)
                    elif channel == 'query_cache_invalidation':
                        await self.handle_cache_invalidation(data)

        except Exception as e:
            logger.error(f"Error in update listener: {e}")

    async def handle_data_update(self, event: Dict):
        """Handle incoming data update event"""
        logger.info(f"Received data update: {event}")

        # Broadcast to WebSocket clients
        await self.connection_manager.broadcast({
            'event': 'data_updated',
            'data': event
        }, source_id=str(event.get('source_id')))

    async def handle_cache_invalidation(self, event: Dict):
        """Handle cache invalidation event"""
        logger.info(f"Received cache invalidation: {event}")

    async def get_system_state(self) -> Dict:
        """
        Get current system state

        Returns:
            Dict with system status
        """
        if not self.redis_client:
            return {
                'status': 'disconnected',
                'cache_enabled': False
            }

        try:
            # Get cache stats
            cache_keys = 0
            async for key in self.redis_client.scan_iter(match="query_cache:*"):
                cache_keys += 1

            return {
                'status': 'connected',
                'cache_enabled': True,
                'cached_queries': cache_keys,
                'active_websockets': sum(len(conns) for conns in self.connection_manager.active_connections.values()),
                'timestamp': datetime.utcnow().isoformat()
            }

        except Exception as e:
            logger.error(f"Error getting system state: {e}")
            return {
                'status': 'error',
                'error': str(e)
            }

    async def heartbeat(self):
        """
        Send periodic heartbeat to maintain connections
        Run this in background task
        """
        while True:
            try:
                # Send ping to all WebSocket clients
                await self.connection_manager.broadcast({
                    'event': 'ping',
                    'timestamp': datetime.utcnow().isoformat()
                })

                await asyncio.sleep(30)  # Every 30 seconds

            except Exception as e:
                logger.error(f"Heartbeat error: {e}")
                await asyncio.sleep(30)

# Global instance
sync_service = StateSyncService()

# FastAPI integration
async def websocket_endpoint(websocket: WebSocket, source_id: str = None):
    """WebSocket endpoint for real-time updates"""
    await sync_service.connection_manager.connect(websocket, source_id)

    try:
        while True:
            # Receive messages from client
            data = await websocket.receive_json()

            # Handle client messages
            if data.get('type') == 'ping':
                await websocket.send_json({'type': 'pong'})
            elif data.get('type') == 'subscribe':
                # Handle subscription
                pass

    except WebSocketDisconnect:
        sync_service.connection_manager.disconnect(websocket)
    except Exception as e:
        logger.error(f"WebSocket error: {e}")
        sync_service.connection_manager.disconnect(websocket)
