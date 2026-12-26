# -*- coding: utf-8 -*-
"""百工秘试 / 点阵连线（Flow Free · Numberlink）求解器

游戏里的「百工秘试」控制台、新地图大宝箱、偃甲副本控制台都是这一套规则：

* 每种颜色有两个端点，必须用一条路径连通
* 路径只能上下左右走相邻格
* 路径之间不交叉、不重叠（一格最多被一条路径占用）
* 有的关卡要求铺满整个棋盘，有的不要求

做法是带回溯的 DFS + 剪枝：

1. 一条路径走完再开下一条 —— 任意解都能按这个顺序重排，所以不会漏解，
   却能把「先画红色还是先画蓝色」这种重复枚举全部省掉
2. MRV：下一步可走方向最少的颜色优先推进
3. 每个未完成颜色，末端到配对端点做 BFS 可达性检查，断了立刻回溯
4. 要求铺满时，每个空格连通块必须至少有一个「入口」（未完成颜色的末端
   或还没启动的端点相邻），否则这块永远填不上
5. 走法按到目标端点的曼哈顿距离排序，第一个解通常就已经很直
"""

import time

DIRS = ((1, 0), (-1, 0), (0, 1), (0, -1))


class _Timeout(Exception):
    pass


class FlowSolver:
    """w 列 h 行，pairs 是 [[(x1, y1), (x2, y2)], ...]，坐标从 0 开始"""

    def __init__(self, w, h, pairs, fill_all=True, budget=8.0):
        self.w = int(w)
        self.h = int(h)
        self.pairs = [((int(a[0]), int(a[1])), (int(b[0]), int(b[1])))
                      for a, b in pairs]
        self.n = len(self.pairs)
        self.fill_all = bool(fill_all)
        self.budget = float(budget)

        self.grid = [[-1] * self.w for _ in range(self.h)]
        self.starts = []
        self.goals = []
        for ci, (a, b) in enumerate(self.pairs):
            for p in (a, b):
                if not (0 <= p[0] < self.w and 0 <= p[1] < self.h):
                    raise ValueError("端点 %r 超出 %dx%d 棋盘" % (p, self.w, self.h))
            self.starts.append(a)
            self.goals.append(b)
            self.grid[a[1]][a[0]] = ci
            self.grid[b[1]][b[0]] = ci

        self.ends = [None] * self.n
        self.done = [False] * self.n
        self.path = [[] for _ in range(self.n)]

        self.solutions = []
        self.limit = 1
        self.skip = 0
        self.nodes = 0
        self.t0 = 0.0
        self.timed_out = False

    # ── 小工具 ─────────────────────────────────────
    def _inside(self, x, y):
        return 0 <= x < self.w and 0 <= y < self.h

    def _moves(self, ci):
        """末端这一步能走到的格：空格，或者自己的配对端点（走进去即完成）"""
        ex, ey = self.ends[ci]
        gx, gy = self.goals[ci]
        out = []
        for dx, dy in DIRS:
            nx, ny = ex + dx, ey + dy
            if not self._inside(nx, ny):
                continue
            if (nx, ny) == (gx, gy):
                out.append((nx, ny))
            elif self.grid[ny][nx] == -1:
                out.append((nx, ny))
        # 优先朝目标方向走，第一个解更直
        out.sort(key=lambda p: abs(p[0] - gx) + abs(p[1] - gy))
        return out

    def _reachable(self, ci, src=None):
        """src（默认末端，还没起步就从起点算）还能不能走到配对端点（只走空格）"""
        gx, gy = self.goals[ci]
        if src is None:
            src = self.ends[ci] if self.ends[ci] is not None else self.starts[ci]
        ex, ey = src
        if (ex, ey) == (gx, gy):
            return True
        seen = {(ex, ey)}
        stack = [(ex, ey)]
        while stack:
            x, y = stack.pop()
            for dx, dy in DIRS:
                nx, ny = x + dx, y + dy
                if (nx, ny) == (gx, gy):
                    return True
                if not self._inside(nx, ny) or (nx, ny) in seen:
                    continue
                if self.grid[ny][nx] == -1:
                    seen.add((nx, ny))
                    stack.append((nx, ny))
        return False

    def _all_reachable(self):
        """每个还没连通的颜色，都得还能走到自己的配对端点（必要条件）"""
        for ci in range(self.n):
            if self.done[ci]:
                continue
            if not self._reachable(ci):
                return False
        return True

    def _walkable_deg(self, x, y):
        """这一格有几个「同一条路径能用的进出方向」

        空格各算一个；某个还没连上的颜色的末端 / 起点 / 终点挨着它也算，
        但只取「同一个颜色相邻最多的那个」—— 一格只能属于一条路径，
        相邻两个不同颜色的端点并不等于两个方向。
        """
        e = 0
        per_color = {}
        for dx, dy in DIRS:
            nx, ny = x + dx, y + dy
            if not self._inside(nx, ny):
                continue
            v = self.grid[ny][nx]
            if v == -1:
                e += 1
            elif not self.done[v]:
                if (self.ends[v] == (nx, ny) or self.starts[v] == (nx, ny)
                        or self.goals[v] == (nx, ny)):
                    per_color[v] = per_color.get(v, 0) + 1
        return e + (max(per_color.values()) if per_color else 0)

    def _fill_prune(self):
        """要求铺满时的两条硬剪枝：

        1. 某空格可进出的方向 < 2 —— 路径从一格进来必须再从另一格出去，
           空格又不可能当端点，等于死胡同
        2. 空格连通块一个入口都没有 —— 这块永远填不上
        """
        seen = set()
        for sy in range(self.h):
            for sx in range(self.w):
                if self.grid[sy][sx] != -1 or (sx, sy) in seen:
                    continue
                blk = [(sx, sy)]
                seen.add((sx, sy))
                i = 0
                touch = False
                while i < len(blk):
                    cx, cy = blk[i]
                    i += 1
                    if self._walkable_deg(cx, cy) < 2:
                        return True
                    for dx, dy in DIRS:
                        nx, ny = cx + dx, cy + dy
                        if not self._inside(nx, ny):
                            continue
                        v = self.grid[ny][nx]
                        if v == -1:
                            if (nx, ny) not in seen:
                                seen.add((nx, ny))
                                blk.append((nx, ny))
                        elif not self.done[v]:
                            if (self.ends[v] == (nx, ny)
                                    or self.starts[v] == (nx, ny)
                                    or self.goals[v] == (nx, ny)):
                                touch = True
                if not touch:
                    return True
        return False

    # ── 搜索 ───────────────────────────────────────
    def _found(self):
        if self.skip > 0:
            self.skip -= 1
            return False
        sol = {}
        for ci in range(self.n):
            if len(self.path[ci]) >= 2:
                sol[ci] = list(self.path[ci])
        if not sol:
            return False
        self.solutions.append(sol)
        return len(self.solutions) >= self.limit

    def _dfs(self, filled):
        self.nodes += 1
        if (self.nodes & 127) == 0 and time.time() - self.t0 > self.budget:
            raise _Timeout

        active = [ci for ci in range(self.n)
                  if self.ends[ci] is not None and not self.done[ci]]

        if not active:
            if all(self.done):
                if not self.fill_all or filled == self.w * self.h:
                    return self._found()
                return False
            # 所有在走的路径都画完了，起一条新的 —— 挑「第一步选择最少」的那色
            best, best_n = None, 99
            for ci in range(self.n):
                if self.done[ci] or self.ends[ci] is not None:
                    continue
                self.ends[ci] = self.starts[ci]
                k = len(self._moves(ci))
                self.ends[ci] = None
                if k < best_n:
                    best, best_n = ci, k
                    if k <= 1:
                        break
            if best is None or best_n == 0:
                return False
            self.ends[best] = self.starts[best]
            self.path[best] = [self.starts[best]]
            ok = self._dfs(filled)
            self.ends[best] = None
            self.path[best] = []
            return ok

        # 所有还没连上的颜色都得还能走到自己的配对端点
        if not self._all_reachable():
            return False
        if self.fill_all and self._fill_prune():
            return False

        # MRV：可走方向最少的优先
        best, best_moves = None, None
        for ci in active:
            mv = self._moves(ci)
            if not mv:
                return False
            if best is None or len(mv) < len(best_moves):
                best, best_moves = ci, mv
                if len(mv) == 1:
                    break

        px, py = self.ends[best]
        goal = self.goals[best]
        for nx, ny in best_moves:
            if (nx, ny) == goal:
                self.done[best] = True
                self.ends[best] = None
                self.path[best].append((nx, ny))
                if self._dfs(filled):
                    return True
                self.path[best].pop()
                self.done[best] = False
                self.ends[best] = (px, py)
            else:
                self.grid[ny][nx] = best
                self.ends[best] = (nx, ny)
                self.path[best].append((nx, ny))
                if self._dfs(filled + 1):
                    return True
                self.path[best].pop()
                self.ends[best] = (px, py)
                self.grid[ny][nx] = -1
        return False

    # ── 对外 ───────────────────────────────────────
    def solve(self, limit=1, skip=0):
        """返回解的列表；每条解是 {颜色序号: [(x,y), ...]}（含两端点）"""
        self.solutions = []
        self.limit = max(1, int(limit))
        self.skip = max(0, int(skip))
        self.nodes = 0
        self.t0 = time.time()
        self.timed_out = False
        try:
            self._dfs(2 * self.n)
        except _Timeout:
            self.timed_out = True
        except RecursionError:
            self.timed_out = True
        return self.solutions


def solve(w, h, pairs, fill_all=True, limit=1, skip=0, budget=8.0):
    """便捷入口：solve(6, 6, [[(0,0),(5,5)], ...])"""
    s = FlowSolver(w, h, pairs, fill_all=fill_all, budget=budget)
    return s.solve(limit=limit, skip=skip)


def best_paths(w, h, pairs, fill_all=True, budget=8.0, tries=6):
    """先按给定模式求解；无解就自动换另一种（填满 / 不填满）再试一次。

    返回 (paths, used_fill_all, note)。paths 为空表示确实解不出来。
    """
    for mode in ((True, False) if fill_all else (False, True)):
        s = FlowSolver(w, h, pairs, fill_all=mode, budget=budget)
        sols = s.solve(limit=1)
        if sols:
            note = "" if mode == s.fill_all else ""
            return sols[0], mode, s.nodes
        if s.timed_out:
            return {}, mode, -1
    return {}, fill_all, 0


def validate(w, h, pairs):
    """检查题面本身有没有问题，返回错误文字（没问题返回空串）"""
    if not pairs:
        return "还没有放端点：先在棋盘上点几下，同色点两个。"
    spot = {}
    for ci, (a, b) in enumerate(pairs):
        for p in (a, b):
            x, y = p
            if not (0 <= x < w and 0 <= y < h):
                return "端点超出棋盘范围。"
            if p in spot:
                return "两个端点在同一个位置了。"
            spot[p] = ci
    if len(pairs) > 7:
        return "颜色最多 7 种。"
    return ""


if __name__ == "__main__":
    # 自检：几个经典盘面
    tests = [
        ("5x5 三色（要求填满）", 5, 5,
         [[(0, 0), (4, 4)], [(0, 4), (4, 0)], [(2, 0), (2, 4)]], True),
        ("6x6 四色", 6, 6,
         [[(0, 0), (0, 5)], [(5, 0), (5, 5)], [(2, 2), (3, 3)], [(0, 3), (5, 2)]], True),
        ("6x6 不要求填满", 6, 6,
         [[(1, 1), (4, 4)], [(1, 4), (4, 1)]], False),
    ]
    for name, w, h, pairs, fill in tests:
        t = time.time()
        sols = solve(w, h, pairs, fill_all=fill, limit=1)
        ms = (time.time() - t) * 1000
        ok = bool(sols)
        print(f"{name}: {'OK' if ok else '无解'}  {ms:.0f}ms")
        if ok:
            for ci, p in sorted(sols[0].items()):
                print("   色%d 长 %d：%s" % (ci, len(p), " → ".join(f"{x},{y}" for x, y in p)))


def fill_diagnosis(w, h, pairs):
    """铺满模式的快速可行性判断，返回 (是否可能, 说明)

    三条硬判据，都是必要条件，几微秒就能算完，不用等 DFS：

    1. 一格只能放一个端点
    2. 各颜色按最短路走的格数之和不能超过总格数
    3. 总格数与这个和必须同奇偶

    第 3 条最容易被人忽略：路径每多绕一格，占的格子就多 2 个，
    所以「要多占的格数」永远是偶数。要是差成奇数，说明这盘端点没摆全，
    怎么连都铺不满 —— 与其让 DFS 白跑几秒，不如直接说清楚。
    """
    total = w * h
    if not pairs:
        return False, "一个端点都还没有。"
    used = {}
    for ci, (a, b) in enumerate(pairs):
        for c in (a, b):
            c = (int(c[0]), int(c[1]))
            if c in used:
                return False, ("第 %d 行第 %d 列摞了两个端点，一格只能一个。"
                               % (c[1] + 1, c[0] + 1))
            used[c] = ci
    mins = [abs(a[0] - b[0]) + abs(a[1] - b[1]) + 1 for a, b in pairs]
    s = sum(mins)
    if s > total:
        return False, ("%d×%d 只有 %d 格，这 %d 组端点最短就要占 %d 格，装不下。"
                       % (w, h, total, len(pairs), s))
    gap = total - s
    if gap % 2:
        return False, ("%d×%d 共 %d 格，这 %d 组端点最短也要占 %d 格、还差 %d 格。"
                       "但每绕一格只多占 2 格，奇数补不平 —— 端点没摆全，"
                       "数一下游戏里有几对颜色。"
                       % (w, h, total, len(pairs), s, gap))
    return True, ""
