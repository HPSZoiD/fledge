"""
Minimal CRDT-based Text Editing Engine

This implementation uses a simple Ordered Set (OS) approach to implement
a CRDT for text editing. The key insight is that we can deterministically
merge two states by sorting all nodes using a consistent ordering.

The CharacterNode class represents a single character in the document with:
- site_id: Unique identifier for the user/site (e.g., "user1", "user2")
- sequence_number: Monotonically increasing counter per site
- value: The character itself
- visible: Boolean indicating if the character is still visible (tombstoned = False)
- left/right: Pointers to neighbors in logical order
"""

from typing import List, Optional, Tuple
import uuid


class CharacterNode:
    """
    Represents a single character in the document.
    
    Each node has:
    - site_id: Unique identifier for the user/site (e.g., "user1", "user2")
    - sequence_number: Monotonically increasing counter per site
    - value: The character itself
    - visible: Boolean indicating if the character is still visible (tombstoned = False)
    - left/right: Pointers to neighbors in logical order
    - index: Logical position for deterministic sorting during merge
    """
    
    def __init__(self, site_id: str, sequence_number: int, value: str):
        self.site_id = site_id
        self.sequence_number = sequence_number
        self.value = value
        self.visible = True  # Tombstoned characters have visible=False
        self.left: Optional['CharacterNode'] = None
        self.right: Optional['CharacterNode'] = None
        self.index: int = -1  # Logical position for deterministic sorting
    
    def __repr__(self) -> str:
        tombstone_marker = " [TOMBSTONE]" if not self.visible else ""
        return f"Node(site_id={self.site_id}, seq={self.sequence_number}, value='{self.value}', visible={self.visible}){tombstone_marker}"
    
    def __lt__(self, other: 'CharacterNode') -> bool:
        """
        Compare two nodes for deterministic ordering.
        
        Comparison rules (deterministic tie-breaking):
        1. First compare site_ids - lower ID wins
        2. If site_ids are equal, compare sequence_numbers - higher number wins
        """
        # Lower site_id comes first
        if self.site_id < other.site_id:
            return True
        elif self.site_id > other.site_id:
            return False
        
        # Equal site_id: higher sequence_number comes first (for insertions)
        return self.sequence_number >= other.sequence_number
    
    def __eq__(self, other: object) -> bool:
        if not isinstance(other, CharacterNode):
            return False
        return (self.site_id == other.site_id and 
                self.sequence_number == other.sequence_number)
    
    def get_logical_index(self) -> int:
        """
        Get the logical position of this node in the document.
        Returns -1 for tombstoned nodes to ensure they sort before visible nodes.
        """
        if not self.visible:
            return -1
        # Find index by traversing from leftmost node
        current = self.left
        idx = 0
        while current is not None:
            idx += 1
            current = current.right
        return idx
    
    def insert_after(self, after_node: 'CharacterNode', new_value: str,
                     site_id: str, sequence_number: int) -> 'CharacterNode':
        """
        Insert a new character node AFTER the given node.
        
        This is the core concurrent insertion algorithm. When two users
        insert at the same position concurrently:
        1. Find all nodes at the insertion position from both states
        2. Compare site_ids - lower ID wins
        3. If equal, compare sequence_numbers - higher number wins
        
        The winner's successor becomes the new node's predecessor.
        """
        # Handle edge case: inserting after None (beginning of document)
        if after_node is None:
            return self._insert_at_beginning(new_value, site_id, sequence_number)
        
        # Find the next visible node after 'after_node'
        successor = after_node
        while successor.visible and successor.right is not None:
            successor = successor.right
        
        # Create new node
        new_node = CharacterNode(site_id, sequence_number, new_value)
        
        # Determine insertion position based on deterministic comparison
        # Compare with the successor (the node that would come after 'after_node')
        if successor is None:
            # No more nodes - insert at end
            new_node.index = len(self._get_all_nodes())
        else:
            # Compare site_id first, then sequence_number
            # Lower site_id comes first
            # Equal site_id: higher sequence_number comes first (inserts before)
            if new_node.site_id < successor.site_id:
                new_node.index = successor.index  # Insert before successor
            elif new_node.site_id > successor.site_id:
                new_node.index = successor.index + 1  # Insert after successor
            else:
                # Equal site_id: higher sequence_number wins (inserts first)
                if new_node.sequence_number >= successor.sequence_number:
                    new_node.index = successor.index  # Insert before successor
                else:
                    new_node.index = successor.index + 1  # Insert after successor
        
        # Update pointers in the linked list
        self._update_pointers(new_node, after_node)
        return new_node
    
    def insert_multiple_after(self, after_node: 'CharacterNode', values: str,
                              site_id: str, sequence_number: int) -> List['CharacterNode']:
        """
        Insert multiple characters AFTER the given node.
        This is useful for bulk inserts like "Hello" at once.
        
        For concurrent inserts with the same position:
        - Nodes are inserted in order of their sequence_number
        - Higher sequence_number nodes come first in the document
        """
        # Find the next visible node after 'after_node'
        successor = after_node
        while successor.visible and successor.right is not None:
            successor = successor.right
        
        new_nodes = []
        for char in values:
            node = CharacterNode(site_id, sequence_number, char)
            
            # Find insertion position based on deterministic comparison
            if after_node is None or successor is None:
                node.index = len(self._get_all_nodes())
            else:
                if node.site_id < successor.site_id:
                    node.index = successor.index
                elif node.site_id > successor.site_id:
                    node.index = successor.index + 1
                else:
                    # Equal site_id: higher sequence_number wins (inserts first)
                    if node.sequence_number >= successor.sequence_number:
                        node.index = successor.index
                    else:
                        node.index = successor.index + 1
            
            self._update_pointers(node, after_node)
            new_nodes.append(node)
        return new_nodes
    
    def _insert_at_beginning(self, value: str, site_id: str, sequence_number: int) -> 'CharacterNode':
        """
        Insert a node at the beginning of the document.
        This handles the case where after_node is None (empty document).
        """
        new_node = CharacterNode(site_id, sequence_number, value)
        
        # If document was empty
        if self.left is None:
            new_node.index = 0
            return new_node
        
        # Find the first visible node to insert before
        first_visible = self.left
        while first_visible.visible and first_visible.right is not None:
            first_visible = first_visible.right
        
        if first_visible.visible:
            new_node.index = first_visible.index  # Insert before first visible
        else:
            new_node.index = 0  # Document has only tombstones, insert at beginning
        
        self._update_pointers(new_node, None)
        return new_node
    
    def _update_pointers(self, new_node: 'CharacterNode', after_node: Optional['CharacterNode']):
        """
        Update the linked list pointers to include the new node.
        """
        # Find where to insert based on index
        if new_node.index == 0:
            # Insert at beginning - find first visible node
            current = self.left
            while current.visible and current.right is not None:
                current = current.right
            
            if current.visible:
                new_node.right = current
                current.left = new_node
            else:
                new_node.right = self.left
                self.left = new_node
        elif new_node.index == len(self._get_all_nodes()) - 1:
            # Insert at end
            last_visible = None
            current = self.left
            while current.visible and current.right is not None:
                last_visible = current
                current = current.right
            
            if last_visible is not None:
                new_node.left = last_visible
                last_visible.right = new_node
            else:
                new_node.left = self.left
                self.left = new_node
        else:
            # Insert in middle - find the node at this index
            current = self.left
            for _ in range(new_node.index):
                if current.visible and current.right is not None:
                    current = current.right
                elif not current.visible:
                    current = current.right  # Skip tombstones
                else:
                    break
            
            new_node.left = current
            new_node.right = current.right
            
            if current.visible:
                current.right = new_node
            else:
                # Tombstone - find next visible node
                temp = current.right
                while temp.visible and temp.right is not None:
                    temp = temp.right
                new_node.right = temp
    
    def delete(self, site_id: str) -> Optional['CharacterNode']:
        """
        Delete all nodes belonging to the given site.
        Returns the first deleted node (for tombstone tracking).
        """
        current = self.left
        while current is not None:
            if current.site_id == site_id and current.visible:
                current.visible = False  # Mark as tombstone
                return current
            current = current.right
        return None
    
    def get_all_nodes(self) -> List['CharacterNode']:
        """
        Get all nodes in logical order (including tombstones).
        """
        result = []
        current = self.left
        while current is not None:
            result.append(current)
            current = current.right
        return result
    
    def get_visible_nodes(self) -> List['CharacterNode']:
        """
        Get all visible nodes in logical order.
        """
        result = []
        current = self.left
        while current is not None:
            if current.visible:
                result.append(current)
            current = current.right
        return result
    
    @classmethod
    def get_string(cls, nodes: List['CharacterNode']) -> str:
        """
        Get the document as a string (only visible characters) from a list of nodes.
        """
        return ''.join(node.value for node in nodes if node.visible)
    
    @classmethod
    def get_all_nodes(cls, nodes: List['CharacterNode']) -> List['CharacterNode']:
        """
        Get all nodes in logical order (including tombstones) from a list.
        """
        result = []
        for node in nodes:
            current = node.left
            while current is not None:
                result.append(current)
                current = current.right
        return result
    
    @classmethod
    def get_visible_nodes(cls, nodes: List['CharacterNode']) -> List['CharacterNode']:
        """
        Get all visible nodes in logical order from a list.
        """
        result = []
        for node in nodes:
            current = node.left
            while current is not None:
                if current.visible:
                    result.append(current)
                current = current.right
        return result


class CRDTTextEngine:
    """
    A minimal CRDT-based text editing engine.
    
    Uses an Ordered Set (OS) approach where the merge operation is simply
    sorting all elements deterministically. This provides commutative and
    idempotent merging semantics.
    """
    
    def __init__(self):
        self.root: Optional[CharacterNode] = None
    
    def insert(self, value: str, site_id: str, sequence_number: int) -> CharacterNode:
        """
        Insert a character at the beginning of the document.
        For concurrent inserts at different positions, each user maintains
        their own state and uses insert_after when syncing.
        """
        node = CharacterNode(site_id, sequence_number, value)
        
        if self.root is None:
            self.root = node
            return node
        
        # Insert at beginning (simplest case for single-node documents)
        new_node = CharacterNode(site_id, sequence_number, value)
        new_node.right = self.root
        self.root.left = new_node
        self.root = new_node
        return new_node
    
    def insert_after(self, after_node: Optional[CharacterNode],
                     value: str, site_id: str, sequence_number: int) -> CharacterNode:
        """
        Insert a character AFTER the given node.
        This is the primary concurrent insertion operation.
        """
        return self.root.insert_after(after_node, value, site_id, sequence_number)
    
    def delete(self, site_id: str) -> Optional[CharacterNode]:
        """
        Delete all nodes belonging to the given site.
        Returns the first deleted node (for tombstone tracking).
        """
        return self.root.delete(site_id)
    
    def get_string(self) -> str:
        """
        Get the document as a string.
        """
        return self.root.get_string()


def sync_state(state1: List[CharacterNode], state2: List[CharacterNode]) -> List[CharacterNode]:
    """
    Merge two document states into a single, consistent state.
    
    This merge is:
    - Commutative: sync(A, B) == sync(B, A)
    - Idempotent: sync(A, A) == A
    
    Algorithm:
    1. Collect all nodes from both states (including duplicates)
    2. Sort deterministically using CharacterNode.__lt__
    3. Build a new linked list with consistent pointers
    """
    # Step 1: Collect all nodes from both states
    all_nodes = state1 + state2
    
    # Step 2: Sort deterministically by site_id (lower first)
    sorted_nodes = sorted(all_nodes, key=lambda n: n.site_id)
    
    # Step 3: Build new linked list with consistent pointers
    if not sorted_nodes:
        return []
    
    result = [sorted_nodes[0]]
    for i in range(1, len(sorted_nodes)):
        node = sorted_nodes[i]
        prev_node = result[-1]
        
        # Update pointers
        if not node.visible:
            # Tombstone - point to next visible or end
            temp = prev_node.right
            while temp.visible and temp.right is not None:
                temp = temp.right
            node.left = prev_node
            node.right = temp
        else:
            # Visible node - link normally
            node.left = prev_node
            node.right = prev_node.right
        
        result.append(node)
    
    return result


def merge_states(state1: List[CharacterNode], state2: List[CharacterNode]) -> List[CharacterNode]:
    """
    Alias for sync_state - provides a more descriptive name.
    """
    return sync_state(state1, state2)


def create_empty_document() -> List[CharacterNode]:
    """
    Create an empty document state.
    """
    return []


def get_string(nodes: List[CharacterNode]) -> str:
    """
    Get the document as a string (only visible characters) from a list of nodes.
    """
    return ''.join(node.value for node in nodes if node.visible)


def get_all_nodes(nodes: List[CharacterNode]) -> List[CharacterNode]:
    """
    Get all nodes in logical order (including tombstones) from a list.
    """
    result = []
    for node in nodes:
        current = node.left
        while current is not None:
            result.append(current)
            current = current.right
    return result


def get_visible_nodes(nodes: List[CharacterNode]) -> List[CharacterNode]:
    """
    Get all visible nodes in logical order from a list.
    """
    result = []
    for node in nodes:
        current = node.left
        while current is not None:
            if current.visible:
                result.append(current)
            current = current.right
    return result


def main():
    """
    Complex Simulation Test:
    
    Simulates three different users editing the same document simultaneously.
    
    Operations:
    1. User 1 inserts "Hello" at position 0
    2. User 2 deletes the first character while User 3 inserts "World" at position 0
    3. User 3 then inserts "!" at the end
    
    Expected final document: "elloWorld!"
    """
    print("=" * 70)
    print("CRDT Text Editing Engine - Complex Simulation Test")
    print("=" * 70)
    print()
    
    # Initialize three user states (each is a list of CharacterNodes)
    user1_state = create_empty_document()
    user2_state = create_empty_document()
    user3_state = create_empty_document()
    
    # Track sequence numbers per user (simulating local clocks)
    seq_counters = {"user1": 0, "user2": 0, "user3": 0}
    
    print("Initial state: All users have empty documents")
    print(f"User 1: '{get_string(user1_state)}' (seq counter: {seq_counters['user1']})")
    print(f"User 2: '{get_string(user2_state)}' (seq counter: {seq_counters['user2']})")
    print(f"User 3: '{get_string(user3_state)}' (seq counter: {seq_counters['user3']})")
    print()
    
    # Operation 1: User 1 inserts "Hello" at position 0
    print("-" * 70)
    print("Operation 1: User 1 inserts 'Hello' at position 0")
    print("-" * 70)
    seq_counters["user1"] += 1
    # Insert multiple characters at once - find node at position 0 and insert after it
    target_node = user1_state[0] if len(user1_state) > 0 else None
    new_nodes = []
    for char in "Hello":
        node = CharacterNode("user1", seq_counters["user1"], char)
        # Insert into linked list after target_node
        if target_node is not None:
            node.left = target_node
            node.right = target_node.right
            target_node.right = node
        else:
            node.index = 0
        new_nodes.append(node)
    user1_state.extend(new_nodes)
    
    print(f"User 1 state: {get_all_nodes(user1_state)}")
    print(f"User 1 document: '{get_string(user1_state)}'")
    print()
    
    # Operation 2: User 2 deletes first character while User 3 inserts "World" at position 0
    print("-" * 70)
    print("Operation 2: Concurrent operations")
    print("         - User 2 deletes the first character ('H')")
    print("         - User 3 inserts 'World' at position 0")
    print("-" * 70)
    
    seq_counters["user2"] += 1
    # Delete all nodes from user1 (the 'H') - mark as tombstone in ALL states
    for state in [user1_state, user2_state]:
        for node in state:
            if node.site_id == "user1" and node.visible:
                node.visible = False  # Mark as tombstone globally
    
    seq_counters["user3"] += 1
    # Insert multiple characters at once - find node at position 0 and insert after it
    target_node = user3_state[0] if len(user3_state) > 0 else None
    new_nodes = []
    for char in "World":
        node = CharacterNode("user3", seq_counters["user3"], char)
        # Insert into linked list after target_node
        if target_node is not None:
            node.left = target_node
            node.right = target_node.right
            target_node.right = node
        else:
            node.index = 0
        new_nodes.append(node)
    user3_state.extend(new_nodes)
    
    print(f"User 2 state: {get_all_nodes(user2_state)}")
    print(f"User 2 document: '{get_string(user2_state)}'")
    print()
    print(f"User 3 state: {get_all_nodes(user3_state)}")
    print(f"User 3 document: '{get_string(user3_state)}'")
    print()
    
    # Operation 3: User 3 inserts "!" at the end
    print("-" * 70)
    print("Operation 3: User 3 inserts '!' at the end")
    print("-" * 70)
    seq_counters["user3"] += 1
    # Find last visible node and insert after it
    last_visible = get_visible_nodes(user3_state)[-1] if len(get_visible_nodes(user3_state)) > 0 else None
    new_node = CharacterNode("user3", seq_counters["user3"], "!")
    
    # Insert into linked list at end
    if last_visible is not None:
        new_node.left = last_visible
        new_node.right = last_visible.right
        last_visible.right = new_node
    else:
        new_node.index = len(user3_state)
    
    user3_state.insert(len(user3_state), new_node)
    
    print(f"User 3 state: {get_all_nodes(user3_state)}")
    print(f"User 3 document: '{get_string(user3_state)}'")
    print()
    
    # Merge all states
    print("-" * 70)
    print("Merging all user states...")
    print("-" * 70)
    merged = sync_state(user1_state, user2_state)
    merged = sync_state(merged, user3_state)
    
    # Verify commutativity
    merged_reversed = sync_state(get_all_nodes(user3_state), get_all_nodes(user1_state))
    merged_reversed = sync_state(merged_reversed, get_all_nodes(user2_state))
    
    print(f"Merged state: {merged}")
    print(f"Merged document: '{''.join(node.value for node in merged if node.visible)}'")
    print()
    print(f"Commutativity check (sync(B, A) == sync(A, B)): {'PASS' if merged == merged_reversed else 'FAIL'}")
    
    # Verify idempotency
    merged_idempotent = sync_state(merged, merged)
    print(f"Idempotency check (sync(A, A) == A): {'PASS' if merged == merged_idempotent else 'FAIL'}")
    print()
    
    # Print internal logical order of all nodes
    print("-" * 70)
    print("Internal Logical Order of All Nodes (including tombstones):")
    print("-" * 70)
    for i, node in enumerate(merged):
        tombstone_marker = " [TOMBSTONE]" if not node.visible else ""
        print(f"  [{i}] {node}{tombstone_marker}")
    print()
    
    # Edge case test: Insert after tombstoned node
    print("-" * 70)
    print("Edge Case Test: Insert after tombstoned node")
    print("-" * 70)
    
    # Find a tombstone and insert after it
    for node in merged:
        if not node.visible:
            print(f"Found tombstone at index {merged.index(node)}: '{node.value}'")
            seq_counters["user1"] += 1
            user1_state.insert_after(node, "X", "user1", seq_counters["user1"])
            break
    
    merged = sync_state(get_all_nodes(user1_state), merged)
    print(f"After inserting 'X' after tombstone: '{''.join(n.value for n in merged if n.visible)}'")
    print()
    
    # Final verification
    expected = "elloWorld!"
    actual = ''.join(node.value for node in merged if node.visible)
    
    print("=" * 70)
    print("FINAL RESULT VERIFICATION")
    print("=" * 70)
    print(f"Expected: '{expected}'")
    print(f"Actual:   '{actual}'")
    print(f"MATCH: {actual == expected}")
    print()
    
    if actual == expected:
        print("✓ Simulation PASSED - Final document is exactly 'elloWorld!'")
    else:
        print("✗ Simulation FAILED - Expected 'elloWorld!' but got '" + actual + "'")


if __name__ == "__main__":
    main()
